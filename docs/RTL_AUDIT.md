# RTL audit against the "synthesizable RTL" checklist

> **Status:** dated audit record (started 2026-12-13; last update 2026-12-16
> reflected in the update block below; findings retained, current verification
> counts in `verif/README.md`).
> 2026-12-13. Every `src/*.v` file checked against the ten-item summary from
> Adam Teman's *How to write Synthesizeable RTL* (the "Code Verification
> Checklist" slide), plus a lint pass. Result: **8 pass, 1 deliberate
> deviation, 1 qualified deviation**, and **three defects found and fixed**
> (F65–F67) with a regression test or a rebuild behind each; two further
> findings (F68, F69) were added in later entries, so the findings section
> covers **F65–F69**.
> Rules and rationale: `docs/VERILOG_RTL_GUIDELINES.md`.
> This RTL (pre-2026-12-17) is included in the signed-off `sram_g38` build
> (2026-12-16; `docs/SRAM_VARIANT.md`). The 2026-12-17 increments below are
> post-signoff RTL and require a fresh harden before being claimed as GDS.
>
> **Update 2026-12-16.** The dated audit below (F65–F69) is retained as the
> rationale record. The current lint gate is `tools/verify/run_lint.sh`
> (Verilator 5.055); it passes with no errors and no `WIDTH*` / `LATCH` /
> `MULTIDRIVEN` / `UNOPTFLAT` / `CASEINCOMPLETE` warnings (remaining notices:
> 22 BLKSEQ, 6 UNUSEDSIGNAL, 1 UNUSEDPARAM — the 15 engine sticky wires are
> now used). SymbiYosys proofs in `verif/formal/` also drove two RTL corrections
> after this audit: same-cycle capture-arm + start gating, and atomic FIFO
> clear (`fifo_clear`) overriding same-cycle push/pop at the single FIFO update
> site.
>
> **Update 2026-12-17 (post-`sram_g38`).** Added USB low-speed pair mode
> (`CODEC_CFG[14]` PAIR_EN: widened `codec_cfg[14:0]`, pair complement in
> `tx_drive_bit` and the Manchester mid-tick; auto-clock still bypasses it)
> and host-visible sticky overflow/error flags (`HOST_TX_OVR`, per-engine
> `tx_ovr` set on a direct host push into a full TX FIFO, engine sticky
> `rxovr/timeout/config/stuff/crcerr` exposed in `RX_STATUS` upper bits and the
> global `0x0E` summary; `0x02` pulses `CFG_STICKY_CLR` to each engine).
> `pe_top` gained `FIFO_DEPTH`/`HOST_DEPTH` parameters (default 8); all
> hard-coded `5'd8` bridge/status comparisons were replaced by `FIFO_FULL` /
> `HOST_FULL`. Verification: engine **47/47**, chip top **58/58** on Icarus
> and Verilator, rustdv 4/4 components (85 transactions), Marlin stress 7/7
> tests (4,932 randomized cases + 19 sticky-flag checks + smoke), formal 4/4,
> lint pass, mutation suites re-run.

## How it was checked

```bash
# structural scan: always sensitivities, case/default, non-synthesizable constructs
python3 audit_rtl.py
# block scan: clk/rst inside combinational code, reset in clocked blocks
python3 audit_blocks.py
# lint (behavioural SRAM: the PDK macro is not available outside the flow)
verilator --lint-only -Wall -Wno-fatal -Wno-TIMESCALEMOD -Wno-DECLFILENAME \
  -DPE_SRAM_BEHAV --top-module tt_um_protoemu \
  src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_64x32.v \
  src/pe_sync.v src/spi_slave.v
# second opinion
iverilog -g2012 -Wall -DPE_SRAM_BEHAV -s tt_um_protoemu -o /tmp/lint.vvp src/*.v
```

Tools: Verilator 4.038, Icarus Verilog 11.0 (Ubuntu 22.04 packages). The two
scripts are ad-hoc; their output is reproduced below.

## Verdict

| # | Lecture item | Verdict | Evidence |
|---|---|---|---|
| 1 | Clock and reset not on the RHS of any `always @*` or `assign` | **pass** | 6 combinational blocks, none references `clk`/`rst_n`; no `assign` does |
| 2 | No clock-domain crossing | **pass** | one clock; every external pin enters through `pe_sync` (2 FF + edge detect, `pe_sync.v:28-44`) before any logic uses it |
| 3 | All combinational `if`s have an `else` | **pass in effect** | each `always @*` assigns defaults at the top before any `if` (e.g. `pe_engine.v:172-192`, `pe_top.v:513-520`); not every `if` has a literal `else`. Verilator: no LATCH |
| 4 | All `case` options covered and/or `default` | **pass** | one `case (f_imm[1:0])` (`pe_engine.v:934`) has no `default` because it enumerates all four 2-bit values; every other `case` has `default`. Verilator: no CASEINCOMPLETE |
| 5 | Every LHS in `if`/`else`/`case` assigned for all conditions | **pass in effect** | defaults per block; no latch inferred (Verilator LATCH = 0) |
| 6 | An LHS in `assign`/`always @*` is an LHS only in that block | **pass** | Verilator MULTIDRIVEN = 0. The `drv_*` registers written from `apply_sideset`/`tx_drive_bit` are tasks inlined into the single clocked block, so they still have one driver |
| 7 | All combinational sensitivity lists use `always @*` | **pass** | all six use `@*`; no hand-written lists. Icarus notes `@*` is sensitive to all words of `hrx_mem`/`htx_mem` (benign, and the reason F64 existed) |
| 8 | All sequential blocks have `(posedge clk or negedge rst_)` | **deliberate deviation** | this design uses **synchronous** active-low reset: `always @(posedge clk) if (!rst_n)` (`pe_engine.v:552`, `pe_top.v:254,453`, `pe_sync.v:30`, `spi_slave.v:44,72`). Do not "fix" it to the slide |
| 9 | No logic in sequential blocks; the block maps directly to a flip-flop | **qualified deviation** | every `<=` LHS is a flop, but `pe_engine`'s clocked block also computes blocking temps (`bit_cnt_next`, `ci_op/ci_imm/ci_cnt`, `push_rx_byte`, …). They are assigned before use and never read across edges, so no state is inferred; Verilator reports one BLKSEQ at `pe_engine.v:553` |
| 10 | No combinational loops (no LHS affected by itself in RHS) | **pass** | Verilator UNOPTFLAT = 0; the pin resolver reads only registered drive state |

Two items deserve the reasoning, not just the verdict:

- **#8.** The lecture prefers asynchronous assert / synchronous release. This
  project chose synchronous reset inside the clocked block: one reset style,
  no reset nets in the combinational logic, and the reset is held long enough
  by the wrapper. The FPGA bench wrapper (`fpga/z7010_top.v`) *does* use an
  async button reset — that is board conditioning, not the ASIC RTL.
- **#9.** A microsequencer cannot avoid next-state logic in its clocked block;
  the slide's intent is "no hidden state, every LHS is a flop". The blocking
  temps are the repo's way of respecting the single-assignment-site rule
  (`pe_engine.v:17-18`); the alternative is a second combinational block that
  would obscure where state is updated.

## Findings

### F65 — host FIFO pointers were wider than their arrays *(fixed)*

`pe_top.v` declared 8-entry host FIFOs and **4-bit** pointers
(`HOST_DEPTH = 8`, `htx_mem[0:7]`, `htx_wr/rd` `[3:0]`). The pointers
incremented without masking and indexed the arrays directly, so after the 16th
operation they addressed entries 8-15. Verilator truncated to 3 bits (worked by
accident); Icarus ignored out-of-range writes and returned X on reads.

Fixed by sizing the pointers like the engine FIFOs:
`localparam HPTRW = $clog2(HOST_DEPTH); reg [HPTRW-1:0] htx_wr, htx_rd, …`.
Lint now reports **zero** `htx_/hrx_` width warnings.

Two regression tests were added *first* and confirmed to fail on the old RTL:
`test_host_tx_fifo_wraps_without_reordering` (24 bytes HOST_TX → UART) and
`test_host_rx_fifo_wraps_without_reordering` (20 received bytes → HOST_RX),
both checking order across the wrap.

### F66 — `SIM=verilator` dropped `-DPE_SRAM_BEHAV` *(fixed)*

Both `verif/*/Makefile` set the define and later reset `COMPILE_ARGS` for
Verilator (`COMPILE_ARGS := --timing -Wno-fatal`), so the SRAM macro became an
unresolved module: `%Error-MODMISSING: RM_IHPSG13_2P_64x32_c2`. The define is
now repeated in the Verilator assignment. With that, both suites run on
Verilator for the first time with the SRAM store.

### F67 — OSS CAD Suite's cocotb shadowed the venv's *(fixed in `env.sh`)*

`env.sh` activates the venv and then prepends OSS CAD Suite's `bin`, which also
ships `cocotb-config`. The makefiles therefore used OSS's cocotb (Python 3.11,
built for glibc 2.38) and the Verilator link failed on Ubuntu 22.04:
`libgpilog.so: undefined reference to __isoc23_strtoul@GLIBC_2.38`. `env.sh`
now re-prepends `$VIRTUAL_ENV/bin` after the OSS block, so `cocotb-config`
comes from the venv while `verilator`/`iverilog` still come from OSS CAD Suite.

### F68 — OSS CAD Suite's `vvp` wrapper breaks cocotb's libpython *(fixed in `env.sh`)*

OSS CAD Suite's `iverilog`/`vvp` are wrappers that exec the real binaries under
the suite's own loader and library path. Cocotb's VPI then dlopens
`/usr/lib/…/libpython3.10.so.1.0`, which resolves libexpat from that path and
fails: `undefined symbol: XML_SetHashSalt16Bytes`. The distro Icarus 11 works.
`env.sh` now creates `~/tools/sim-bin/{iverilog,vvp}` symlinks to the system
binaries and puts them ahead of the suite, so Icarus runs on the distro build
while `verilator` and `yosys` still come from OSS CAD Suite.

### F69 — CRC-32 widening width bugs *(fixed during primitive #2)*

Widening the LFSR to 32 bits exposed two width slips that the 32-bit probe
alone did not catch until lint and the append test were added:

- `crc_idx = crc_w - 1` truncated 6 bits to 5 (`WIDTHTRUNC`); fixed with
  5-bit arithmetic (`crc_w[4:0] - 5'd1`: width 32 maps to index 31).
- `CRC_OP` append loaded `{1'b0, crc_w[4:0]} - 1` as the bit count: for
  width 32 that wraps to **63**, so append would shift 64 bits. Fixed to
  `crc_w - 6'd1` (31) in both the non-chained site and the chained handover
  (`ci_op == OP_CRC_OP`), and covered by `test_crc32_append_zeroes_state`
  and `test_crc32_chained_append_zeroes_state` (`tools/crc32_mutants.sh`
  mutants 4 and 5 killed).

## Results after the fixes (snapshot 2026-12-15, CRC-32 + stuff_thr + capture + area/speed audit)

> The counts in this section are the dated snapshot at that audit; current
> counts and the formal-driven fixes are in the update note at the top and in
> `verif/README.md`.

| Check | Icarus 11.0 (distro) | Verilator 5.055 (OSS) |
|---|---|---|
| Engine suite | **36/36 PASS** | **36/36 PASS** |
| Top suite | **30/30 PASS** | **30/30 PASS** |
| Mutants (w2 + w3) | **8/8 killed** | (killed via Icarus) |
| CRC-32 mutants (`tools/crc32_mutants.sh`) | **5/5 killed** | — |
| stuff_thr mutants (`tools/stuff_thr_mutants.sh`) | **5/5 killed** | — |
| capture mutants (`tools/capture_mutants.sh`) | **5/5 killed** | — |
| misc-opcode mutants (`tools/misc_mutants.sh`) | **3/3 killed** | — |
| Lint | — | no LATCH / MULTIDRIVEN / UNOPTFLAT / CASEINCOMPLETE; **0 WIDTH warnings** (was 9 WIDTHEXPAND); remaining 22 BLKSEQ, 6 UNUSEDSIGNAL, 1 UNUSEDPARAM (sticky wires now used) |

### Synthesis probe (PDK installed)

`tools/w1_build.sh --synth`, Yosys 0.71 with the CMOS5L slow liberty
(`sg13cmos5l_stdcell_slow_1p08V_125C.lib`, CIEL `e73adb40…`), refreshed
after edge capture and the 2026-12-15 area/speed audit:

| Variant | Chip area | Sequential |
|---|---|---|
| Engine + 64×32 program store (behavioural), CAPTURE=0 | **283,114.7 µm²** | 137,854.5 µm² (48.69 %) |
| Engine core only (store blackboxed), CAPTURE=0 | **101,996.7 µm²** | 37,623.4 µm² (36.89 %) |
| Engine core, CAPTURE=1 (capture logic) | **107,425.2 µm²** | 40,807.7 µm² (37.99 %) |
| Engine + store, CAPTURE=1 | **299,147.2 µm²** | 144,223.0 µm² (48.21 %) |

(Pre-CRC-32 baseline: 269,462.7 / 89,171.8 µm². The first CRC-32+stuff_thr
implementation was 290,266.6 / 109,692.7 µm²; the 2026-12-15 audit reduced
the CAPTURE=0 core by **7,696.0 µm²/engine** (7.0 %) and CAPTURE=1 by
6,905.9 µm². Edge capture adds **+5,428.5 µm²** versus the final CAPTURE=0
core, with the two non-capture engines pruning it. Full-store measurements
move with ABC mapping and are not used for the logic delta.)

### 2026-12-15 area/speed/sync audit

- **CRC-32 combinational datapath** — replaced the 32-bit
  `(1 << width) - 1` mask barrel shifter with a 32-bit comparator mask
  (`crc_w > bit_index`) and shared the next-state terms between TX and RX
  (`crc_fb0 = crc_base_m ^ (crc_top ? crc_poly_m : 0)`, `crc_fb1 = crc_fb0 ^
  crc_poly_m`). Behaviour is cycle-identical (all CRC tests, incl. the new
  SHIFT_IO test, pass); core area drops 7,089.4 µm²/engine before the chain
  gating, and 7,696.0 total.
- **SHIFT_IO CRC feed made explicit** — `tx_drive_bit` now suppresses its CRC
  feed when `sh_rx` is active; the RX sample is the single feed in full
  duplex (previously implicit in assignment order). Golden mirrors it and
  `test_crc_shift_io_feeds_rx_only` checks the serial CRC-16 result.
- **Dead timer state removed** — `now`, `ts` and the side-set `REBASE` write
  are gone from RTL and golden; the timer already used `dly_cnt`. `ISA.md`
  and `ASSISTIVE_PRIMITIVES.md` now document `REBASE` as a legacy no-op.
  (Synthesis already pruned these dead flops; the change removes RTL/golden
  state and simulation noise.)
- **Config width trim** — `codec_cfg` is 15 bits (bit 14 = PAIR_EN added
  2026-12-17) and `crc_ctrl` 9 bits in the engine (only used fields stored);
  `pe_top` keeps 16-bit readback shadows.
- **Pin resolver width** — `om*_x == vp[4:0]` removes all 9 WIDTHEXPAND
  warnings.
- **Chain prefetch gated by `cd_chain`** — port-B prog[pc+1]/prog[pc+2]
  reads and `pf_latch`/`chain_instr/valid` updates only run when chaining is
  enabled; non-chain programs no longer touch the SRAM port for lookahead.
- **Dead wires removed** — `pc_next1`/`pc_next2`.

### Hardening feedback (g16 → g22)

- `sram_g16` (old RTL, halo 10) reached DRT initial 103,466 → pass 1 81,422 →
  pass 2 74,645, then stopped at the start of iteration 3 (`EXIT=137`); not a
  floor.
- `sram_g17` (audit RTL, halo 5/10) still overflowed GRT (1,149 / 106
  macro-crossing nets) and DRT stopped at pin access.
- **Full-top synthesis evidence:** LibreLane Yosys state for g14/g16 is
  **527,344.25 µm² / 36,619 gates**; the g17 tree is **504,811.82 µm² /
  34,318 gates** = **−22,532.4 µm² (−4.27 %), −2,301 gates (−6.3 %)**.
  The synthesis saving is real; placement re-optimisation makes the movable
  placement-area delta look smaller (584,626.9 vs 588,392 µm²).
- `sram_g18` (audit RTL, halo 10/10) was stopped in DRT's 0th iteration at
  60 % (45,670 violations) after GRT again warned `GRT-0115` (final usage
  1,235,883); no floor. Post-CTS/resizer stdcell area is **583,765 µm²**
  (total with macros 741,628; utilization 61.38 %) versus Yosys synthesis
  504,811.82 µm² — **~79 kµm² / ~11.6 k instances added by CTS/resizer**,
  with buffers 10,059 (83,408 µm²), timing-repair 4,640 (65,208 µm²) and
  clock buffers 517 (13,673 µm²): ~28 % of stdcell area is buffering, driven
  by hold repair (hold WNS −0.296 ns; setup WNS 0.0).
- `sram_g19`/`g20` were CUGR flow experiments that failed before routing /
  at DRT guide init (`RT_MIN_LAYER` missing; `[DRT-0218]` guide mismatch).
- `sram_g21` (GRT_ADJUSTMENT 0.15) reached DRT 0th iteration 81,306
  violations and was stopped at iteration 1 10 %.
- `sram_g22` uses **SYNTH_STRATEGY AREA 3** (ORFS area script): synthesis area
  **481,351.6 µm²** vs DELAY-4 504,811.8 µm² (−23,460, −4.7 %), pre-PnR setup
  worst +9.53 ns slow, 0 setup violations; post-CTS standard-cell area
  **560,579 µm²** vs g18 583,765 (−23,186), hold WNS −0.122 ns vs −0.296.
  DRT stopped in 0th iteration at 70 % (36,898 violations); no floor.
  `sram_g23` added TritonRoute pin-access/via options but aborted at pin
  access with `DRT-0073` (no access point for two `sg13cmos5l_nand4_1`
  pins under the Metal1 via-in-pin option); no route/floor.

So the store costs ≈ **180,291 µm²** as flops against **52,621 µm²** for the
`RM_IHPSG13_2P_64x32_c2` macro — a 3.4× ratio that matches the branch's
decision to move to SRAM (`docs/SRAM_VARIANT.md`).

### Dead logic and style (no behaviour change)

| Item | Where | Note |
|---|---|---|
| `now`, `ts`, `REBASE` timer state | `pe_engine.v`, `golden.py` | **fixed** — dead (`ts` written never read, `now` only fed `ts`); removed from RTL+golden; ISA documents `REBASE` as legacy no-op |
| `pc_next1`, `pc_next2` | `pe_engine.v` | **fixed** — removed dead wires |
| `codec_cfg[15]`, `crc_ctrl[15:9]` | `pe_engine.v` | **fixed** — engine regs trimmed to 15/9 bits (`codec_cfg[14]` is PAIR_EN since 2026-12-17); `pe_top` shadows remain 16-bit for readback |
| CRC mask barrel shifter / duplicated step | `pe_engine.v` | **fixed** — comparator mask and shared `crc_fb0/fb1` terms; see audit above |
| chain prefetch | `pe_engine.v` | **fixed** — gated by `cd_chain`; reduces SRAM port activity for non-chain programs |
| `prog_waddr[7:6]` | `pe_engine.v` | **fixed in `sram_g40`** — all 8 bits are used by the 256×32 program store |
| `sh[7]`, `wr_sh[31:24]` | `spi_slave.v:63,64` | partial words unused |
| `a_din` | `pe_sram_256x32.v:22` | port A is read-only by design |
| engine sticky wires unconnected | `pe_top.v` | **fixed 2026-12-17** — timeout/rx-overflow/config/stuff/CRC stickies are exposed in per-engine `RX_STATUS` bits 16–20 and global `0x0E` bits 8–25 (engine TX direct-push overflow in `TX_STATUS` bit 6 / `0x0E` bits 11–13); `0x02` clears them |
| `project.v` had no `timescale` | `src/project.v` | **fixed** — added `timescale 1ns/1ps`, so Verilator no longer errors with TIMESCALEMOD |
| `om*_x == vp` comparisons | `pe_top.v` | **fixed** — compare against `vp[4:0]`; all 9 WIDTHEXPAND warnings gone |

### Post-`sram_g38` RTL increment (2026-12-17)

- `src/pe_engine.v`: `codec_cfg[14:0]`; `cd_pair`; `tx_drive_bit` local `lvl`
  + pair CLK complement; Manchester mid-tick pair complement; internal
  write-only `CFG_STICKY_CLR` (`4'h9`) clearing the five sticky flags.
- `src/pe_top.v`: parameters `FIFO_DEPTH`/`HOST_DEPTH` (default 8) with
  `FIFO_FULL`/`HOST_FULL`; `host_tx_ovr` and `tx_ovr0..2` stickies; `0x02`
  clear pulses to the engines; status/flag read decode; no change to the
  bridge arbitration logic.
- `tools/golden.py`: `cd_pair`, `tx_bit_path` D+ level + pair CLK, Manchester
  mid-tick pair complement.
- Programs: `programs/usb_tx_pair.asm` (12 words), `programs/manchester_pair.asm`
  (4 words); `programs/usb_tx.asm` unchanged as the single-line fixture.
- Tests: 3 engine tests in `verif/engine/test_usb.py`, 4 top tests in
  `verif/top/test_top.py` (USB pair top + host TX, engine TX, engine RX
  overflow flags/clear), 1 Marlin test `host_overflow_sticky_flags`.
- Lint warnings after the change: 22 BLKSEQ, 6 UNUSEDSIGNAL, 1 UNUSEDPARAM;
  no errors and no width/latch/loop/case warnings.

### Post-`sram_g39` RTL increment (2026-12-18, `sram_g40`)

- `src/pe_sram_256x32.v`: `RM_IHPSG13_2P_256x32_c2_bm_bist` 256×32 two-port
  macro wrapper; BIST inputs tied low and `A_BM`/`B_BM` tied high; behavioural
  `PE_SRAM_BEHAV` model is 256×32 with one-cycle latency.
- `src/pe_engine.v`: full 8-bit fetch/load/prefetch addresses (no `pc[5:0]`
  truncation); 256-record capture counters (`cap_wptr/cap_rptr` 9 bits,
  `cap_count[8:0]`); `MATCH` reads any 8-bit lane of ISR/OSR (`IMM[2:1]` lane,
  `IMM[0]` source) instead of only lane 0.
- `src/pe_top.v`: `PROG_DEPTH = 256`; `CAP_STATUS[11:10]` carries count[8:7]
  (9-bit count up to 256) while preserving legacy low-bit positions.
- Tests: `test_engine.py::test_wide_program_256_words` (72-word program; fetch
  and execute word 70), `test_match.py::test_match_any_byte_lane` (ISR lane 1),
  `test_capture.py::test_capture_stops_when_full` (256-record saturation + read
  past record 64). Formal `capture.sby` proves count ≤ 256 and full ⇔ count=256.
- Lint warnings after the change: 22 BLKSEQ, 5 UNUSEDSIGNAL, 1 UNUSEDPARAM;
  no errors and no width/latch/loop/case warnings.

## What this audit does not prove

- Lint is not synthesis: the PDK macro was replaced by the behavioural model.
- Style compliance is not function: the co-simulation and the suites are what
  prove behaviour (`docs/VERIFICATION.md`).
- F65 is a real defect regardless of lint: iverilog's out-of-range semantics
  and Verilator's truncation are both "whatever the tool does", not a design.
