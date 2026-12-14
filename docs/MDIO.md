# MDIO — a clause 22 master (the STA side) in microcode

`programs/mdio_master.asm`, engine 0, **14 words** of the 64-word store.
Judged on the wire by `verif/top/test_mdio.py` against a PHY BFM that is
written independently of the program — the header bit by bit on the wire, the
read half at the host (see "How it is judged" below).

MDIO is the PHY management bus of IEEE 802.3 clause 22: an Ethernet MAC or
switch (the STA) reads and writes the registers of a PHY with it. Two wires:

| Wire | Direction | Role |
|---|---|---|
| MDC | master only, push-pull | clock, ≤ 2.5 MHz, **no minimum** |
| MDIO | bidirectional, open-drain style, board pull-up | data; the PHY drives it during the read turnaround and the 16 data bits |

## Frame

Every bit is one MDC cycle, MSB first. One frame per pass of the program:

| Bits | Content | Driven by |
|---|---|---|
| 32 | preamble: MDIO high (released) | master (a release, so the pull-up) |
| 2 | start `{1, 1}` | master |
| 2 | opcode: `01` read (a write frame would be `10`) | master |
| 5 | PHY address `PHY[4:0]` | master |
| 5 | register address `REG[4:0]` | master |
| 2 | turnaround `{Z, 0}` for a read | master releases on TA0, **PHY** drives TA1 |
| 16 | register contents `D[15:0]` | **PHY** |

The preamble **is implemented** (32 MDC cycles with MDIO released high). It is
conventional rather than mandatory — clause 22 permits preamble suppression —
and it costs one instruction here, so a PHY that expects it gets it.

A write frame is *not* implemented — see "What is not implemented".

## Clocking: the auto-clock path, and the numbers

The program uses the engine's auto-clock (`CODEC_CFG[7:6] = 01`, `CPOL = 0`,
`CPHA = 0`; the whole config word is `0x50`, which is also MSB-first), not
`SET_PINS` toggling. One shift instruction then produces a run of bits on an
exact `BIT_PERIOD` grid:

* the first bit leaves the OSR on the issue tick, with MDC low;
* MDC **rises** half a bit period later — the sample instant for both
  directions, and the only instant clause 22 constrains;
* MDC **falls** at the end of the bit cell, and the next bit is launched with
  it. So the master changes MDIO at the MDC falling edge, half a bit period
  before the rising edge the PHY samples it (the strictest of the two
  readings of "MDIO changes on the rising edge": the data is stable well
  before the sample, and holds through it).

**Measured** (`verif/top/test_mdio.py::test_mdio_mdc_timing`; the cycle counts
are what the bench observes, the bench runs at 100 MHz / 10 ns and the ASIC
target is 60 MHz, so the ns / MHz / µs column is computed from the clock):

| Quantity | Measured | At 60 MHz | Clause 22 limit |
|---|---|---|---|
| `BIT_PERIOD` | 24 cycles | 400 ns (computed) | — |
| MDC frequency | — | **2.50 MHz** (computed: 60 MHz / `BIT_PERIOD`) | ≤ 2.5 MHz, **zero margin** |
| MDC high phase | 12 cycles | 200 ns (computed) | ≥ 160 ns ✓ |
| MDC low phase | 12 cycles | 200 ns (computed) | ≥ 160 ns ✓ |
| MDC period at a shift hand-over | 27, 30, 30 cycles | 450 / 500 ns (computed) | no minimum ✓ |
| Frame span (63 periods) | 1527 cycles, **computed from the period list** (60 × 24 + 27 + 30 + 30) | 25.5 µs (computed) | — |

The **60 MHz column is arithmetic, not measurement.** The bench measures the
period in bench clock cycles and multiplies by the target clock; it observes no
silicon, so the hardened timings still come from the pinned-corner STA run
(`docs/SETUP_NIX.md`), not from this table. At `BIT_PERIOD = 24` the frequency
is exactly 60 MHz / 24 = 2.50 MHz, i.e. **zero margin** against the clause 22
maximum — nothing in the program depends on sitting on the limit, and
`BIT_PERIOD = 25` would give 2.40 MHz if margin were wanted (at ~4 % of the
frame rate).

The MDC period is uniform inside a shift and **stretches by 3–6 cycles at the
three instruction boundaries** (preamble → header, header byte 1 → byte 2,
header → turnaround), because one shift is one instruction and the dispatch
gap lands in the low phase. MDC has no minimum period, only the 2.5 MHz
maximum and the 160 ns phase minimums, so a non-uniform-but-slower clock is
legal; the bench asserts exactly which periods stretch and by how much
(`[27, 30, 30]`), so a future change to the phasing cannot pass silently.
At the 100 MHz simulation clock the same program is 4.17 MHz / 120 ns phases:
simulation cycle counts are not silicon nanoseconds, and every number above
is quoted with the clock it belongs to.

Why not `SET_PINS` toggling: MDC has to be a clean clock for 64 consecutive
bits, and `SET_PINS` costs an instruction per edge with the 3-cycle fetch
pipeline inside the bit cell. A bit-banged frame either pads every edge (two
instructions × 64 bits does not fit in 64 words) or leaves the bit period to
the pipeline. The auto-clock gives an exact `BP/2` phase from one instruction
per run of bits.

## Turnaround: a real release, not a driven high

MDIO must be tri-stated by the master from TA0 on. The engine has no
"release the DATA slot" action, so the release is *electrical*: the host marks
the MDIO pin **open-drain** in `PIN_CLASS` (register `0x0C`, bit = vpin id, so
`OD_MASK = 1 << MDIO_VP = 0x40` for vpin 6), and on an open-drain pin
"drive high" is `uio_oe = 0` — the board's pull-up takes the line, and the PHY
can pull it low without contention.

**`PIN_CLASS` is host configuration, not a program directive the loader
writes.** The program declares `.pin_class 0x40` (it lands in
`build/mdio_master.cfg.json`), but `harness_top.load_engine` does not write
register `0x0C`; the test does — `spi_xfer(sim, 0x0C, OD_MASK)` — and checks
the readback before the first frame. **A user of this program must do the
same**, or the turnaround will be the master driving high into the PHY's low.
That failure mode is exercised rather than merely described:
`test_mdio_without_pin_class` leaves register `0x0C` unwritten and asserts that
every preamble and turnaround clock is a push-pull high drive (not a release),
that the PHY's low meets a real high on TA1 and on every zero data bit, and that
the answer is then lost — empty RX FIFO, host IRQ, engine halted — because the
chip reads its own driven level back on `DIN` (`raw[vp] = drv_lvl_sel`,
`src/pe_top.v:633`).
MDC is deliberately *not* open-drain: it is a push-pull clock the master owns.

Measured release, worst case (last header bit driven low, `REG = 0x00`): the
master holds that bit 14 cycles past its rising edge — through the end of its
own bit cell (12 cycles) and two cycles past it, the `SET_PINS` dispatch — and
MDIO is released **16 cycles before the TA0 rising edge** (267 ns at 60 MHz),
i.e. the line is already Z when the TA0 bit cell opens. The bench asserts the
pull-down is off on **every cycle** from the TA0 rising edge to the end of the
frame, not merely at the sampled edges, *and* it asserts the margin itself
(`TA0 - last_pull_down >= BIT_PERIOD/2`, 12 cycles here, 16 measured), so a
master that holds MDIO low into the cycle before TA0 fails the run instead of
being logged. `data = 0x0000` therefore cannot hide a late release behind a
wire level that looks right either way.

## Host interface

Byte-oriented, through the engine's FIFOs; the loop is paced by the host
(`POP_TX` blocks until a byte arrives).

| Direction | Address | Content |
|---|---|---|
| host → engine 0 TX FIFO | `0x19` | byte 1 = frame bits 1..8 = `{1,1,OP1,OP0,PHY4..PHY1}` = `0xD0 \| PHY>>1` for a read |
| host → engine 0 TX FIFO | `0x19` | byte 2 = frame bits 9..14 in its top 6 bits = `((PHY&1)<<7) \| (REG<<2)`; bits 1..0 are not transmitted |
| engine 0 RX FIFO | `0x1A` / status `0x1C` | 2 bytes, big-endian: `D15..D8` then `D7..D0` |

**The header is the host's, not a literal in the program.** The engine has no
ALU: a byte can only reach the OSR from the FIFO, and 14 frame bits therefore
arrive as two bytes and are serialised here. The consequence is deliberate and
worth stating: this program is a clause 22 *frame serialiser + turnaround
sampler*, not a fixed-address poller, and `0xD0` in the table above is the
host's choice of opcode, not the firmware's. It is also what lets the bench
sweep PHY/register addresses that the program has never seen, with the frame
builder in the test as the only copy of the format.

Reading the value back: after `SHIFT_IN 18` the ISR holds
`isr[17] = TA0`, `isr[16] = TA1`, `isr[15:0] = D15..D0` (MSB-first receive), so
`PUSH_RX ., 1` pushes `D15..D8` and `PUSH_RX ., 0` pushes `D7..D0`.

## Failure detect: what happens when nobody answers

TA1 is the PHY's handshake for a read: the PHY pulls MDIO low for it. If
nothing drives the bus, the pull-up makes TA1 read **1**, so the program
interprets `isr[16] == 1` as "no PHY" and does **not** report data:

* no bytes are pushed (the RX FIFO stays empty — not `0xFFFF`, not `0x0000`);
* the host IRQ is raised (`HALT_IRQ target, 0`; sticky in `STATUS[0]`, pin
  `uo_out[1]`, cleared by `0x02`) so the host can tell "dead bus" from "a
  register that reads `0xFFFF`";
* the engine halts, so it does not keep clocking into the void. A new frame
  needs a fresh start (`ENG_CTRL[0]`). The bench reads the halt out of
  `STATUS[4]` (`run0`) rather than inferring it from MDC going quiet, because a
  program blocked on an empty FIFO is quiet as well.

This is stricter than clause 22, which does not require the STA to validate
the turnaround; a bare STA would just return the bytes it read. Two things
this cannot do:

* **TA0 cannot be checked from the master's side.** On a released open-drain
  line "Z" and "1" are the same voltage, so the bench asserts the *release*
  (`PIN_CLASS` readback plus the pull-down-off check), not the master's
  reading of its own Z.
* **A PHY that drives TA1 low and then floats the data is indistinguishable
  from one that drives sixteen 1s** — the wire is high either way. The result
  is `0xFFFF`, reported as valid data.

## What is not implemented

* **Clause 45** (indirect addressing, the wider frame, the ST/decrement
  codes). Clause 22 only.
* **Write frames** (`opcode 10`). A write needs the STA to own TA (`{1,0}`,
  both bits driven) and all 16 data bits, i.e. 18 master-driven bits after the
  address, and the OSR can only be loaded one byte at a time from the FIFO.
  The 64-word budget would take it (TA by `SET_PINS`, then two `POP_TX` +
  `SHIFT_OUT 8` pairs), but each boundary would stretch MDC and it is not
  what this lane was asked to prove. A host that sends byte 1 with `0xA0` in
  the top nibble gets a *broken* frame: the program still releases at TA0 and
  still reads 18 bits as a read.
* **Preamble suppression** (the frame always carries the 32-bit preamble).
* **Post-increment / burst reads** and **multi-PHY scan**: one frame, one
  address, no loop over PHY addresses. Sequencing frames is the host's job
  (`POP_TX` blocks, so frames cannot pile up).

## How to run

The harness loads the **assembled** image, so assemble first. `make asm` picks
`programs/mdio_master.asm` up automatically (the program list is a wildcard):

```bash
nix develop -c make asm                       # build/mdio_master.bin + cfg.json
nix develop -c bash tools/with_lock.sh verif-top sh -c \
  'cd verif/top && make SIM=icarus COCOTB_TEST_MODULES=test_mdio'
```

`verif/top` is shared by every chip-level lane, and the run takes the
`verif-top` flock. When several lanes are active that wait is minutes; the
suite can also be run without the lock in a private build directory, which
touches nothing shared:

```bash
cd verif/top && nix develop ../.. -c env FST= make SIM=icarus \
  SIM_BUILD=sim_build/mdio COCOTB_RESULTS_FILE=/tmp/mdio_results.xml \
  COCOTB_TEST_MODULES=test_mdio
```

Five tests, all green in ~8 s of wall clock (~700 µs of simulated time):

| Test | Asserts |
|---|---|
| `test_mdio_read_frame_and_data` | (a)(b)(c)(d) three frames with different PHY/register addresses and non-palindromic data; the release margin before TA0 |
| `test_mdio_msb_first_and_endpoints` | (d) `0x8001`, `0x0000`, `0xFFFF`, `0xA55A` |
| `test_mdio_no_phy_answering` | (e) the negative case above, and `STATUS[4]` (`run0`) clear, so "halted" is not just "quiet" |
| `test_mdio_without_pin_class` | (g) the `PIN_CLASS` failure mode above, measured on the pins |
| `test_mdio_mdc_timing` | (f) the numbers in the timing table |

## How it is judged (and why it can fail)

`verif/top/test_mdio.py` builds the frame itself — `frame_header()` places the
start bits, opcode, PHY and register address one bit at a time, `full_frame()`
adds the turnaround and the data — and never reads a frame constant out of the
program. The PHY is a local BFM (no harness edit): MDIO is a wired-AND of the
master's pull-down (`uio_oe`, which the chip top asserts only when an
open-drain pin is actually pulled low), the PHY's pull-down and the pull-up;
the PHY samples MDIO on each MDC rising edge and changes its own output one
clock after a rising edge, so each asserted level was launched by the *other*
side within its own bit cell. **The header is judged on the wire; the read half
is judged at the host.** From TA1 on, the level on the wire is the BFM's own
output, so comparing it with the expected frame is a self-check of the model,
never evidence about the DUT; the 16 data bits are checked as the two
big-endian bytes in the RX FIFO instead. The only program-derived values are
`BIT_PERIOD`, the pin map and the `pin_class` declaration, all read from
`build/mdio_master.cfg.json`, plus the shift count (for the expected number of
stretched MDC periods).

The assertions bite because: the header sweep puts `0` and `1` at every
address bit position in turn (a dropped or swapped bit cannot pass); the
data sweep includes values whose bit order differs from its own reverse
(`0x1234`, `0xA55A`, `0xC3A5` — note that `0x8001`, the obvious choice, is
bit-order palindromic and proves nothing about direction); `0x0000` makes the
PHY hold the line low for 16 bits, so a master that never released would look
correct on the wire and is caught only by the per-cycle pull-down check; the
release has to happen at least `BIT_PERIOD/2` cycles before TA0, so a late
release fails rather than being logged; the hand-over periods are compared as a
sorted list (`[27, 30, 30]`), so any other distribution of stretch fails; and
the negative case requires the master to *not* report the floating `0xFFFF` and
to clear `STATUS[4]` (a program parked on an empty FIFO is silent too).

What the bench does **not** judge: TA1 and the 16 data bits on the wire (the
BFM drives them), the TA0 level as the master sees it (Z and 1 are the same
voltage on a released line), and any silicon timing (the 60 MHz numbers are
computed from `BIT_PERIOD`).

Two documentation discrepancies found while writing this, both of which cost
a debug cycle and neither of which is fixed here (this lane may only touch
`programs/mdio_master.asm`, `verif/top/test_mdio.py`, `docs/MDIO.md`):

* **`docs/ISA.md` never states `SET_PINS`'s IMM encoding, and the nearest
  table is the wrong one.** The `SIDE_SET field` table lists `01 = Drive
  Low, 10 = Drive High` — correct for a *side-set* (`[DATA=LOW]`, whose 2-bit
  action code is `01` = low / `10` = high in `src/pe_engine.v`). `SET_PINS`
  packs the same three slots the other way round in each pair: **bit 0 =
  level, bit 1 = oe** (`OP_SET_PINS`, and `tools/golden.py:615`), so
  "drive high" is `0b11`, "drive low" is `0b01` and `0b00` holds. Reading
  the side-set table across gives `0b10`, which is *level 0 with the driver
  on* — a pull-down where a release was meant. That cost a debug cycle here
  (`SET_PINS ., 0x06` pulled MDIO low through the preamble);
  `programs/i2c_master.asm`'s immediates follow the RTL, not the table.
* **`SHIFT_IMM` clobbers the OSR on the auto-clock path.** `docs/ISA.md` says
  `SHIFT_IMM` preserves the OSR (true of the W1 path, which shifts from
  `imm_sh`), but the auto-clock path loads the literal into the OSR
  (`src/pe_engine.v`, `OP_SHIFT_IMM`, `osr <= {f_imm[6:0], 25'd0}`). A
  preamble written as four `SHIFT_IMM 0xFF` therefore silently destroys a
  header byte popped beforehand — measured: the first frame byte came out
  `0x00`. The preamble here is `SHIFT_IN 32` instead, which clocks without
  touching the OSR or driving DATA.
