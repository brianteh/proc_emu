# Week-1 Milestone Record

> 2026-12-12. Status of everything built and verified in Week 1, the defects
> and semantic decisions the verification *process itself* found, and whether
> each is critical to the remaining milestones (W2: codecs/CRC/DPLL + SPI/I²C,
> W3: host bus + FIFOs + bridge, W4: FPGA bench + harden of record, W5:
> 10BASE-T + write-up). Reproduce everything with `bash tools/w1_build.sh`.

## Milestones — all closed

| # | Milestone | Evidence |
|---|-----------|----------|
| 1 | Architecture review of the idea_*.md documents recorded | `docs/ARCH_REVIEW.md` |
| 2 | ISA frozen at v0 (16 opcodes, side-set, COND codes, half-bit delay units) | `docs/ISA.md` |
| 3 | Assembler with labels/conds/side-sets, 4 output formats | `tools/asm.py`, `build/*.lst` |
| 4 | Cycle-accurate golden model — the second, independent ISA implementation | `tools/golden.py` |
| 5 | Engine-0 RTL: 12 of 16 opcodes + 2FF sync/edge front end | `src/pe_engine.v`, `src/pe_sync.v` |
| 6 | Example programs: UART TX (5 words), UART RX (10 words, false-start reject) | `programs/*.asm` |
| 7 | Cycle-exact RTL-vs-golden co-simulation on **two simulators** (Icarus + Verilator), comparing drive slots, PC, state, ISR/OSR, FIFO counts, stickies, IRQ | `verif/engine/`, 2/2 PASS on both |
| 8 | Protocol-level truth independent of the golden model: TX wire decodes `A7 53 00`; RX receives `3C C3 5A` (incl. the frame after a false-start glitch) | test log |
| 9 | Synthesis probe on the CMOS5L worst corner → program-store and engine-count decisions | `docs/W1_SYNTH.md` |

## What the process genuinely found

Each row: what was found, how it was found, and its criticality to
subsequent milestones.

### F1 — SHIFT timing: the first bit lands at the issue cycle

- **Found by:** the TX wire decoder returning corrupted bytes (`0x9C` where
  `0xA7` was sent) while the co-sim was *green* — i.e. RTL and golden agreed
  on a protocol that was wrong. Classic two-implementation blind spot.
- **Correction:** bit *k* of a SHIFT lands at issue + k·BIT_PERIOD — the first
  bit at the issue itself — completion at issue + CNT·BIT_PERIOD
  (`docs/ISA.md` now states this).
- **Criticality: CRITICAL.** Every protocol program from every later week is
  built on this grid. If it were discovered in W3 (host bus) or W4 (bench),
  every program, the golden model and the RTL would have had to move
  together. The RX companion rule — walk the issue point to 1.5T with
  half/full-bit delays before the SHIFT — is now the canonical receive
  construction for I²C (bit sampling), CAN (sample point) and SWD (turnaround
  center) in W2/W3.

### F2 — Timed delays are ISSUE-TO-ISSUE, not execute-to-execute

- **Found by:** design review during the co-sim bring-up; validated by the
  frame-level wire decode (byte rate = 10T + small constant, per-frame
  self-consistent).
- **Rule:** a NOP_DLY with delay D makes the NEXT instruction issue exactly D
  cycles after this one's side-set (FETCH+EXEC give a natural spacing of 2;
  the wait part counts D−2). Pin transitions therefore do not accumulate
  dispatch overhead; asynchronous frames re-anchor at every WAIT_COND edge.
- **Criticality: CRITICAL.** This is the drift-freedom argument the whole
  "determinism by isolation" write-up rests on. Every W2/W3 program and the
  assembler's future timing-admission control (refusing programs whose loops
  cannot meet their own BIT_PERIOD) is defined in these units.

### F3 — Delays are quantized in HALF-BIT units

- **Found by:** writing the RX program — a mid-bit sample needs 1.5T and the
  original IMM×BIT_PERIOD delay could not express it.
- **Rule:** timed delay D = (IMM × BIT_PERIOD) >> 1; IMM=2 is exactly one bit,
  IMM=1 a half bit. Watchdogs use the same quantization.
- **Criticality: HIGH.** Programs already depend on it; changing it would
  silently rescale every delay in every future program. Documented once, in
  the ISA, and both implementations were built to it from day one.

### F4 — The receive funnel convention: ISR is LSB-first, insert at bit 7

- **Found by:** deriving what PUSH_RX should push for a UART byte (first
  received bit = byte LSB).
- **Rule:** `isr <= (isr >> 1) | (bit << 7)`; PUSH_RX pushes `isr[7:0]` and it
  is the byte in wire order. MSB-first modes (SPI mode ordering) arrive with
  the W2 codec config and will select the insert bit — the *convention* stays.
- **Criticality: HIGH.** Every receive program and the crossbar byte stream in
  W3 inherits it; it is also what the golden model asserts against.

### F5 — Verification-harness contract (cocotb 2.x + Icarus)

Three real phenomena, each of which produced a day-one red herring before
being understood and fixed in the harness:
1. Reads in the rising-edge context see **pre-NBA** values — `await
   ReadOnly()` is mandatory before comparing.
2. Stimulus must be written from the **falling edge**; writes issued from a
   post-rise context land after the next edge's flop evaluation and skew the
   DUT one cycle.
3. The pe_sync replica in the Python driver must feed the golden model
   `raw_(m−2)` with edges against `raw_(m−3)` for the engine's consumption at
   rise *m* (empirically calibrated, and now fixed in `WireWorld`).

- **Criticality: CRITICAL.** Every future test (W2 codecs, W3 host bus, W4
   gate-level) reuses `CoSim` and the wire model. Getting this contract wrong
   produces *phantom* RTL/golden mismatches that cost days; with it fixed, a
   mismatch now means a real defect. The contract is documented in the
   testbench docstring — it must not be "simplified" away later.

### F6 — A genuine RTL bug caught only by the second simulator

- **Found by:** Verilator lint (`WIDTHEXPAND`): `SHIFT_IMM`'s OSR load was
  `{24'd0, f_imm[7:1]}` — 31 bits — leaving `osr[31]` stale. Icarus silently
  zero-extends; the tests passed on Icarus. Fixed to `{25'd0, f_imm[7:1]}`.
- **Criticality: MEDIUM today, HIGH as policy.** The defect class (width
  sloppiness that one simulator forgives) is exactly what gate-level sim
  later amplifies into X-propagation surprises. **Policy adopted: every RTL
  change must pass Verilator lint + both simulators before it counts as
  verified.** This is the first entry for the write-up's "things found this
  way" list.

### F7 — Program store: flops are decisively ruled out for the ASIC

- **Found by:** the synthesis probe — a 64-word flop store makes one engine
  **9,819 cells, 57% sequential**; three engines would consume ~29.5K of the
  ~32K-cell budget with nothing left for host bus, codecs, CRC or crossbar.
- **Decision:** the ASIC instantiates `RM_IHPSG13_1P_256x32` per engine (256
  instructions each, full-rate fetch, no arbiter); the flop arm remains the
  parameter for FPGA prototyping and cycle-exact unit sim.
- **Criticality: CRITICAL for W4.** The harden of record depends on the SRAM
  arm plus the CMOS5L `ExtendPowerStripes` PDN recipe; this must be proven in
  P&R before bench week, which is why W4 budgets real time for it. It also
  sets fetch-pipeline expectations: macro-read → decode → execute, steady
  state one instruction per cycle, with the macro's slow-corner timing to be
  checked when the arm exists (fallback: one wait state on taken branches).

### F8 — Engine count = 3, settled with numbers

- **Found by:** core-only synthesis (PROG_DEPTH≈0): engine core =
  **3,608 cells / 61.4k µm²**. Three cores ≈ 10.8K cells, leaving ~20K for
  everything else; a fourth engine buys no protocol the 19-pin budget can
  simultaneously use.
- **Criticality: HIGH.** W2 instances its codec/CRC hardware per engine against
  this budget; W3 sizes the host bus and bridge mux around 3 engines. The
  decision doc (`docs/W1_SYNTH.md`) is the reference point when W2's
  re-measurement happens.

### Minor finds (recorded, not load-bearing)

- `deque([]) == []` is `False` in Python — the TX drain assertion used
  `len()`.
- The decoder's frame-resume offset must land *inside* the stop bit, or it
  skips the next frame's start edge (test-side only).
- `sync_wsl.sh` must exclude WSL-only dirs (`build/`) from `--delete`.

## State going into Week 2

- Everything above is reproducible from a clean WSL setup with
  `tools/w1_build.sh` (assemble → co-sim on both simulators) and
  `tools/w1_build.sh --synth` (mapped-cell probe).
- The golden model is the standing oracle: every W2 opcode lands with
  (a) golden-model semantics first, (b) RTL matching it cycle-exact on both
  simulators, (c) a program that exercises it, (d) a wire-level check that
  does not trust the golden model.
- Verification policy from F6: no change counts until Icarus + Verilator are
  both green.
- Open items carried into W2: implement CRC_OP / LINE_SPEC / FLAG_SYNC with
  their hardware; codec config (CODEC_CFG) and the MSB-first insert-bit
  choice; re-run the synthesis probe with codecs included to confirm F8's
  budget still holds.
