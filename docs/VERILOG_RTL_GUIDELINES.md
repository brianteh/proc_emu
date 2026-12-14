# Writing synthesizable RTL — slide guideline for this repository

> 2026-12-13. A talk outline (and the review checklist at the end) derived from
> Adam Teman's *How to write Synthesizeable RTL* (Bar-Ilan, Dec 2021,
> `youtube.com/watch?v=BIqLk23hE90`), translated into the conventions this
> repository actually uses. It is not a Verilog tutorial: it assumes you have
> written a sequential block and watched it do the wrong thing.
>
> Every rule below points at code here so it can be checked, not believed.
> Deeper reading: `docs/ISA.md` (the encoding), `docs/DATA_PATH.md` (the
> datapath), `docs/VERIFICATION.md` (what proves it), `docs/ASSISTIVE_PRIMITIVES.md`.

## Slide 1 — Title

**Writing synthesizable RTL for the protocol emulator**

- A bug in `src/` costs a re-harden (hours) and a re-run of every suite.
  A bug in `tools/golden.py` costs the same. A misunderstanding of "what
  hardware does this line infer" costs both.
- Goal of this session: one mental model and ~20 rules that keep `src/`
  synthesizable, simulatable and reviewable.

## Slide 2 — What RTL actually is here

- Two kinds of blocks, and only two: **registers** (`always @(posedge clk)`)
  and **combinational clouds** (`always @*`, `assign`).
- `src/pe_engine.v` is almost all registers + a state machine; `src/pe_top.v`
  is mostly wide combinational muxes (the pin resolver, `:567-651`).
- If you cannot say which flop a line writes, you are not writing RTL yet.

## Slide 3 — Rule 0: describe hardware, not a program

- Verilog statements are not executed in order; they describe concurrent
  hardware. "It worked in simulation" is not a property of the hardware.
- Ask of every line: *what gate or flop does this infer?* If the answer is
  "a latch" or "a loop that depends on data", stop.
- The project never sequences behaviour across instructions as if it were
  software: each state does one thing per clock (`S_FETCH`/`S_FETCH2`/`S_EXEC`,
  `pe_engine.v:689-1007`).

## Slide 4 — One clock, one reset style

- One clock, `posedge clk`. No gated clocks, no `negedge clk` logic, no
  internally generated clocks. The whole chip is one domain
  (`docs/FLOW_CONTROL_STAGES.md:312`).
- Reset is **active-low and synchronous** here: `if (!rst_n)` inside the
  clocked block, not in the sensitivity list (`pe_engine.v:557`).
- Every state element has a reset value. An unreset flop is an X in
  simulation and an unknown at power-up.

## Slide 5 — The sequential block

```verilog
always @(posedge clk) begin
  pop_tx_now = 1'b0;              // blocking temps first (see slide 8)
  if (!rst_n) begin
    state <= S_FETCH; pc <= 8'd0; // every reg, every time
  end else begin
    ...
    state <= S_FETCH;             // <= only
  end
end
```

- `<=` everywhere in this block. One assignment site per register — the
  file's own rule (`pe_engine.v:17-18`).
- No combinational `case` feeding a flop from three different places.

## Slide 6 — The combinational block

```verilog
always @* begin                 // never a hand-written sensitivity list
  b_en = 1'b0; b_wen = 1'b0; b_addr = 6'd0; b_din = 32'd0;   // defaults
  if (prog_wr)         begin b_en = 1'b1; ... end
  else if (state == ...) ...
end
```

- Defaults at the top, then override. Every output assigned on every path.
- Pure logic goes in `assign` or a function; a `case` for decode
  (`cond_true_r`, `pe_engine.v:331-357`).

## Slide 7 — Blocking vs nonblocking

| Block | Operator | Infers |
|---|---|---|
| `always @(posedge clk)` | `<=` | flops (update together) |
| `always @*`, `assign` | `=` | gates (evaluate in order) |

- The classic bug: `a = b; b = a;` in a clocked block swaps nothing because
  both happen "instantly"; with `<=` you get two flops that swap.
- Never mix `=` and `<=` on the same signal in the same block.

## Slide 8 — Never read a register you assigned this edge

- In `always @(posedge clk)`, `x <= v; y <= x;` reads the **old** `x`.
  The task that just wrote `x` cannot use the new value.
- The project pattern: compute into a blocking temp, assign once at the end.

```verilog
bit_cnt_next = consumed_data ? cnt_now - 1 : cnt_now;   // temp
bit_cnt <= bit_cnt_next;                                 // one site
```

  Same for `ci_op`/`ci_imm`/`ci_cnt` in the chain path (`pe_engine.v:1144-1197`).
- This rule is written into the file because it cost two debugging rounds
  (F9/F12, `pe_engine.v:429-431`).

## Slide 9 — Sensitivity lists are a bug factory

- `always @*` (or `always_comb`), never a hand list. A missing signal means
  simulation and synthesis disagree.
- The project paid for this: the bridge froze after one FIFO fill because a
  signal read only inside a function was not in the `@*` sensitivity of
  Icarus. Fix: pass the counts as **arguments**, not via the enclosing scope
  (`pe_top.v:474-498`, finding F64).
- External lesson: `function`/`task` bodies do not reliably add signals to
  the sensitivity list in every simulator.

## Slide 10 — Incomplete conditions infer latches

- `if` without `else`, `case` without `default`, or an output assigned on only
  some paths → a latch. Latches break timing analysis and are almost never
  intended.
- The repository removed one: "eliminate bridge dsel latch" (see
  `docs/HISTORY.md` for its current hash).
- Review question: *can every output be assigned in one pass through the
  block?* If not, add the default.

## Slide 11 — `case` discipline

- Every `case` has a `default` (usually `sticky_config + halt`, as in the
  opcode decode, `pe_engine.v:999-1005`).
- Encodings are `localparam`, not literals: `S_FETCH = 4'd0`, `OP_MATCH = 4'hA`.
- Do not rely on `casez` don't-cares for logic; use an explicit mask
  (`MATCH` compares `(byte & MASK)` — `docs/ISA.md`).
- Parallel vs priority: in hardware both cost gates; write the one you mean.

## Slide 12 — One driver per signal

- No `assign` and an `always` writing the same net; no two `always` blocks
  writing the same reg.
- Counters and pointers update **once**: `tx_count_q`/`rx_count_q` at
  `pe_engine.v:1240-1262`, with the reset in the same block.
- A second assignment site is a design smell even when it simulates: it
  implies a mux that nobody drew.

## Slide 13 — Widths and signedness

- Give every signal an explicit range; truncation is silent.
- `$clog2` for derived widths (`localparam PTRW = $clog2(FIFO_DEPTH)`).
- Match widths in comparisons; sign-extend explicitly, never rely on
  context. A 16-bit `dly_timed = (f_imm * bit_period) >> 1` is a 16-bit
  product on purpose (`pe_engine.v:242`).
- Off-by-one here is the most common "works for one value" bug.

## Slide 14 — Constants and parameters

- `localparam` for encodings and derived values: scoped, no text substitution.
- `parameter` for per-instance knobs: `PROG_DEPTH`, `FIFO_DEPTH`, `AW`
  (`pe_engine.v:28-31`); the bench instantiates `FIFO_DEPTH(16)` while the top
  uses 8.
- Avoid `define` inside modules; a macro does not respect scope and cannot be
  overridden per instance.

## Slide 15 — Loops and generate

- `for` loops are **unrolled** into parallel hardware: fixed bounds only, no
  data-dependent exit, no `while`, no `break`.
- `generate` for repeated instances and mux trees (`pe_top.v`'s vpin loop).
- A loop that looks like software (`for i` with a runtime limit) either fails
  to synthesise or costs more than you think.

## Slide 16 — Functions and tasks

- `function`: pure, no time, returns a value — `crc_step`, `chain_ok`,
  `pin_bit` (`pe_engine.v:280-292,312-318,417-424`).
- `task`: side effects, no timing controls — `apply_sideset`, `tx_drive_bit`,
  `rx_sample_bit` (`pe_engine.v:372-547`). A task may write module registers,
  which is why the read-back rule (slide 8) exists.
- Both must be synthesizable: no `#`, no `$display`, no dynamic memory.

## Slide 17 — What is not synthesizable (and where it is allowed)

| Construct | In `src/` | In `verif/`, `tools/` |
|---|---|---|
| `#delay` | never | benches only |
| `initial` | never (no power-up init) | allowed |
| `$display`, `$finish` | never | allowed |
| `real`, dynamic arrays, queues | never | allowed |
| `force`/`release` | never | avoid |
| `1'bz` tri-state | never — open-drain is a pin class at the top | — |
| hierarchical reference (`u_top.x`) | never | tests may peek |

## Slide 18 — State machines

- Two blocks: the state register (`state <= next_state`) and the next-state
  cloud. Mixing them hides the transition table.
- `localparam` encoding, a `default` transition, and a defined "illegal
  state" action (`S_HALTED` + `sticky_config`).
- Outputs come from the state (Moore) or from a registered decode; never
  from a combinational loop back into the state register.

## Slide 19 — Latency is a resource; make it explicit

- A register costs a cycle. The SRAM program store costs one: `S_FETCH` issues
  the read, `S_FETCH2` latches it (`pe_engine.v:84,689-697`).
- Document cycle contracts in the header: `pe_sync.v` states exactly what
  `sync`, `rise`, `fall` are relative to `raw`.
- "It works at BP=16" is not a contract; say the cycles.

## Slide 20 — Inputs, edges and clock-domain crossing

- Never sample `ui_in`/`uio_in` directly. Everything enters through
  `pe_sync` (2 flops + edge detect, `pe_sync.v:28-44`).
- Edges (`vpin_rise`, `vpin_fall`) are derived from synchronised values; a
  level comparison across an unsynchronised pin is metastability.
- One clock domain here, so no CDC handshakes — but the *external* peer has
  its own clock, which is why `DPLL` and `WAIT_COND` exist (`docs/ASSISTIVE_PRIMITIVES.md`).

## Slide 21 — Pins, drive enables, open-drain

- RTL never tri-states: a pin has a **level** and an **output-enable**.
  `pe_engine` drives `drv_*_lvl`/`drv_*_oe`; `pe_top` resolves the 19 pins
  (`pe_top.v:561-654`).
- Open-drain is a property of the pin (`PIN_CLASS`), not of the Verilog: low
  drives, high releases.
- Two drivers on one pin is reported as `pin_conflict`; do not "fix" it in
  the program.

## Slide 22 — Timing: simulation is not the judge

- Keep combinational depth short. The known long path is the pin resolver
  (`pe_top.v:567-651`); do not add another wide `case` into it.
- Register wide fan-out; pipeline when a path grows, and say so in the header.
- STA closes the design; the co-sim only proves function
  (`docs/VERIFICATION.md` §9).

## Slide 23 — Naming, layout, file contract

- `snake_case` signals, `UPPER` parameters/`localparam`, `_q` for registered
  copies, `_next` for the combinational value.
- `default_nettype none` at the top, `default_nettype wire` at the bottom
  (every file in `src/`).
- One module per file; header comment states the contract, the clock, the
  reset, and what the module is *not*.

## Slide 24 — The verification contract is part of the code change

- Touch `src/pe_engine.v` → `tools/golden.py` changes in the **same commit**,
  or the cycle-exact co-sim fails. That is the point.
- The co-sim compares 17 observables every cycle (`verif/engine/harness.py:141`).
- Run both simulators (`SIM=icarus`, `SIM=verilator`); they disagree on
  `always @*` sensitivity (F64) and on nothing else here.
- Datapath change → add a mutant the suite must kill (`tools/w2_mutants.sh`).

## Slide 25 — The lecture's own errata, as a lesson

The pinned comment on the talk corrects Slide 14 of the original deck:

- `count_en` was assigned wrongly; it should be
  `assign count_en = (state == CNTUP) | (state == CNTDN);`
- the `next_count` assignments in the combinational block should be
  **blocking** (`=`), not nonblocking (`<=`).

Both are exactly slides 7 and 10: combinational logic uses `=`, and a
next-state cloud is combinational. Even teaching material ships the bug the
rule catches.

## Slide 26 — The lecture's summary (its final checklist)

After writing the code, go over this list:

1. Clock and reset signals **do not appear on the RHS** of any `always @*` or
   `assign`.
2. **No clock-domain crossing** occurs.
3. All combinational `if`s have a corresponding `else`.
4. All `case` options are covered and/or a `default` case is provided.
5. All LHS in an `if`/`else`/`case` are assigned for all conditions.
6. An LHS in an `assign`/`always @*` is an LHS **only in that block**.
7. All combinational sensitivity lists use the `always @*` notation.
8. All sequential blocks have `(posedge clk or negedge rst_)`.
9. **No logic in sequential blocks** — `always @posedge` blocks map directly to
   a flip-flop from the standard-cell library.
10. No combinational loops: no LHS is affected by itself in the RHS.

## Slide 27 — How this repository measures up (audited 2026-12-13)

| # | Verdict | Why |
|---|---|---|
| 1 | pass | six combinational blocks, none reads `clk`/`rst_n`; no `assign` does |
| 2 | pass | one clock; every external pin passes through `pe_sync` first |
| 3 | pass in effect | defaults at the top of each `@*` block instead of a literal `else`; no latch |
| 4 | pass | every `case` has `default`; the one that does not enumerates all four 2-bit values |
| 5 | pass in effect | defaults cover all paths; Verilator reports no latch |
| 6 | pass | Verilator MULTIDRIVEN = 0; the `drv_*` writes from tasks are one inlined block |
| 7 | pass | all six use `@*`; no hand lists (and F64 explains why) |
| 8 | **deliberate deviation** | this design uses synchronous reset: `always @(posedge clk) if (!rst_n)`. Do not change it to match the slide |
| 9 | **qualified deviation** | every `<=` LHS is a flop, but the clocked block also computes blocking temps; they infer no state (Verilator: one BLKSEQ) |
| 10 | pass | Verilator UNOPTFLAT = 0 |

Full evidence, the exact commands, tool versions and the findings are in
`docs/RTL_AUDIT.md` — including the three defects the audit found and fixed
(F65 host-FIFO width, F66 a Verilator define dropped by the Makefile, F67 a
cocotb PATH collision), each with a regression test or a green rebuild behind
it.

## Slide 28 — Repository additions (not in the lecture)

1. Every `always @(posedge clk)` uses `<=` only; every `always @*` uses `=` only.
2. Every register is reset in the same block (synchronous reset, see slide 27).
3. Every combinational output has a default and is assigned on all paths.
4. One assignment site per signal; no signal is read after being written in the same clocked block.
5. Widths and signs explicit; no silent truncation (the host FIFO bug is exactly this).
6. No `#delay`, `initial`, `$display`, `real`, `1'bz`, hierarchical refs in `src/`.
7. Inputs only through `pe_sync`; no raw pins.
8. New combinational logic is not added to the pin-resolver path without a timing note.
9. `tools/golden.py` updated in the same commit.
10. Both simulators green; mutants still killed.
11. New public behaviour → a line in `docs/ISA.md` / `DATA_PATH.md`.
12. The commit message says what hardware changed, not what the diff looks like.
13. Lint before you push: `verilator --lint-only -Wall -Wno-fatal` with
    `-DPE_SRAM_BEHAV`; a new WIDTH/LATCH/MULTIDRIVEN is a finding, not noise.

## Slide 29 — Where to go next

- `docs/ISA.md` — the instruction set you are implementing.
- `docs/DATA_PATH.md` — how a byte moves, with cycle counts and RTL lines.
- `docs/ASSISTIVE_PRIMITIVES.md` + `docs/PRIMITIVES.md` — what the RTL gives a
  protocol, and what is worth adding.
- `docs/RTL_AUDIT.md` — the checklist applied to this codebase, with evidence.
- `docs/VERIFICATION.md` — how a change is proven, and what is not.
- `src/pe_engine.v` — read the header, then `tx_drive_bit` and `rx_sample_bit`;
  they are the two places almost every protocol change touches.
