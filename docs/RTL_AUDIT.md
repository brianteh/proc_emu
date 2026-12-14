# RTL audit against the "synthesizable RTL" checklist

> 2026-12-13. Every `src/*.v` file checked against the ten-item summary from
> Adam Teman's *How to write Synthesizeable RTL* (the "Code Verification
> Checklist" slide), plus a lint pass. Result: **8 pass, 1 deliberate
> deviation, 1 qualified deviation, and one real defect found** (F65).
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

### F65 — the host FIFO pointers are wider than their arrays *(open)*

`pe_top.v` declares 8-entry host FIFOs and **4-bit** pointers
(`HOST_DEPTH = 8`, `htx_mem[0:7]`, `htx_wr/rd` `[3:0]`, `:215-221`). The
pointers increment without masking and are used directly as indices
(`:369,373,459,469,558`), so after the 16th operation they address entries
8-15, which do not exist. Verilator reports these as WIDTH warnings and
truncates the index to 3 bits; Icarus ignores out-of-range writes and returns
X on out-of-range reads. The ring works *only by accident* where the index is
truncated, and simulations can diverge from silicon.

The engine FIFOs do not have this problem: they size their pointers with
`PTRW = $clog2(FIFO_DEPTH)` (`pe_engine.v:295`).

Fix: size the host pointers the same way — `localparam HPTRW =
$clog2(HOST_DEPTH); reg [HPTRW-1:0] htx_wr, htx_rd, hrx_wr, hrx_rd;` — and
increment by `1'b1`. No test currently pushes enough bytes in one direction to
cross the wrap, which is why it has survived.

### Dead logic and style (no behaviour change)

| Item | Where | Note |
|---|---|---|
| `ts` written, never read | `pe_engine.v:196,395,1033` | 16 dead flops + a write port; the timer uses `dly_cnt`, not `ts` |
| `crc_top`, `pc_next1`, `pc_next2` | `pe_engine.v:262,277,278` | declared wires, never used; synthesis prunes them |
| `codec_cfg[15:10]`, `crc_ctrl[15:8]` | `pe_engine.v:233,234` | free config bits (the pair-mode plan uses [10]) |
| `prog_waddr[7:6]` | `pe_engine.v:37` | 64-word store, 8-bit port: two unused address bits |
| `sh[7]`, `wr_sh[31:24]` | `spi_slave.v:63,64` | partial words unused |
| `a_din` | `pe_sram_64x32.v:21` | port A is read-only by design |
| engine sticky wires unconnected | `pe_top.v:144-148` | **known gap**, documented in `docs/DATA_PATH.md:45-48`: timeout/overflow/stuff/CRC flags never reach the host |
| `project.v` has no `timescale` | `src/project.v` | Verilator errors with TIMESCALEMOD unless suppressed; add `timescale 1ns/1ps` like the other files |
| `om*_x == vp` comparisons | `pe_top.v:589-599` | 5-bit vs 32-bit loop variable; benign, silence by making the loop variable `[4:0]` |

## What this audit does not prove

- Lint is not synthesis: the PDK macro was replaced by the behavioural model.
- Style compliance is not function: the co-simulation and the suites are what
  prove behaviour (`docs/VERIFICATION.md`).
- F65 is a real defect regardless of lint: iverilog's out-of-range semantics
  and Verilator's truncation are both "whatever the tool does", not a design.
