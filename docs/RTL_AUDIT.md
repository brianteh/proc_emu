# RTL audit against the "synthesizable RTL" checklist

> 2026-12-13. Every `src/*.v` file checked against the ten-item summary from
> Adam Teman's *How to write Synthesizeable RTL* (the "Code Verification
> Checklist" slide), plus a lint pass. Result: **8 pass, 1 deliberate
> deviation, 1 qualified deviation**, and **three defects found and fixed**
> (F65-F67), each with a regression test or a rebuild behind it.
> Rules and rationale: `docs/VERILOG_RTL_GUIDELINES.md`.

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

## Results after the fixes (2026-12-14, incl. CRC-32 + stuff_thr primitives)

| Check | Icarus 11.0 (distro) | Verilator 5.055 (OSS) |
|---|---|---|
| Engine suite | **34/34 PASS** | **34/34 PASS** |
| Top suite | **30/30 PASS** | **30/30 PASS** |
| Mutants (w2 + w3) | **8/8 killed** | (killed via Icarus) |
| CRC-32 mutants (`tools/crc32_mutants.sh`) | **5/5 killed** | — |
| stuff_thr mutants (`tools/stuff_thr_mutants.sh`) | **5/5 killed** | — |
| capture mutants (`tools/capture_mutants.sh`) | **5/5 killed** | — |
| Lint | — | no LATCH / MULTIDRIVEN / UNOPTFLAT / CASEINCOMPLETE; host FIFO width warnings 0; no CRC/stuffer/capture width warnings |

### Synthesis probe (PDK installed)

`tools/w1_build.sh --synth`, Yosys 0.71 with the CMOS5L slow liberty
(`sg13cmos5l_stdcell_slow_1p08V_125C.lib`, CIEL `e73adb40…`), refreshed
after CRC-32:

| Variant | Chip area | Sequential |
|---|---|---|
| Engine + 64×32 program store (behavioural) | **290,266.6 µm²** | 137,854.5 µm² (47.49 %) |
| Engine core only (store blackboxed) | **109,692.7 µm²** | 37,623.4 µm² (34.30 %) |
| Engine core, CAPTURE=1 (capture logic) | **114,331.1 µm²** | 40,807.7 µm² (35.69 %) |

(Pre-CRC-32 baseline: 269,462.7 / 89,171.8 µm². CRC-32 costs +19,875.9 µm²
of core logic; programmable `stuff_thr` adds +360.0 µm²; edge capture on the
CAPTURE=1 engine adds **+4,638.4 µm²** versus the CAPTURE=0 core, with the
two non-capture engines pruning it. All three are local to the engine; the
full-store measurement moves with ABC mapping and is not used for the logic
delta.)

So the store costs ≈ **180,291 µm²** as flops against **52,621 µm²** for the
`RM_IHPSG13_2P_64x32_c2` macro — a 3.4× ratio that matches the branch's
decision to move to SRAM (`docs/SRAM_VARIANT.md`).

### Dead logic and style (no behaviour change)

| Item | Where | Note |
|---|---|---|
| `ts` written, never read | `pe_engine.v:196,395,1033` | 16 dead flops + a write port; the timer uses `dly_cnt`, not `ts` |
| `pc_next1`, `pc_next2` | `pe_engine.v` | declared wires, never used; synthesis prunes them (CRC-32 now uses `crc_top`) |
| `codec_cfg[15:14]`, `crc_ctrl[15:9]` | `pe_engine.v` | free config bits; `codec_cfg[13:10]` = stuff_thr, [10] was the old pair-mode plan bit; `crc_ctrl[8]` is the CRC reflect bit |
| `prog_waddr[7:6]` | `pe_engine.v:37` | 64-word store, 8-bit port: two unused address bits |
| `sh[7]`, `wr_sh[31:24]` | `spi_slave.v:63,64` | partial words unused |
| `a_din` | `pe_sram_64x32.v:21` | port A is read-only by design |
| engine sticky wires unconnected | `pe_top.v:144-148` | **known gap**, documented in `docs/DATA_PATH.md:45-48`: timeout/overflow/stuff/CRC flags never reach the host |
| `project.v` had no `timescale` | `src/project.v` | **fixed** — added `timescale 1ns/1ps`, so Verilator no longer errors with TIMESCALEMOD |
| `om*_x == vp` comparisons | `pe_top.v:589-599` | 5-bit vs 32-bit loop variable; benign, silence by making the loop variable `[4:0]` |

## What this audit does not prove

- Lint is not synthesis: the PDK macro was replaced by the behavioural model.
- Style compliance is not function: the co-simulation and the suites are what
  prove behaviour (`docs/VERIFICATION.md`).
- F65 is a real defect regardless of lint: iverilog's out-of-range semantics
  and Verilator's truncation are both "whatever the tool does", not a design.
