# SRAM three-engine variant — status

> Branch record for the **3-engine SRAM** configuration (≈50 % of the core),
> not the shipped 2-engine flop harden (`LIMITATIONS.md`, `W4_PROGRESS.md`).
> Map and configuration table: `docs/INDEX.md`.

Branch: `feat/three-engine-sram` (off `main` at `d6b7d57`).

## What the variant is

- Program store: 64 x 32 **IHP two-port SRAM** (`RM_IHPSG13_2P_64x32_c2`)
  per engine instead of 2048 flops. Port A fetches, port B loads and
  prefetches the chain successor.
- A synchronous store costs one fetch pipeline stage: `S_FETCH` issues the
  read, `S_FETCH2` latches it, `S_EXEC` runs. `tools/golden.py` models the
  same `FETCH2` state.
- **Three engines.** `pe_top` instantiates `u_e2`; the bridge table, the
  host `0x30` decode and the pin mux already had its slots.
- USB packet chaining is preserved: `prog[pc+1]` is read in `S_FETCH2`,
  `prog[pc+2]` is prefetched into `pf_next`, so the chained bit grid does
  not stretch.

## Verification (snapshot at the SRAM variant landing; both suites green)

| Suite | Result at that date |
|---|---|
| `verif/engine` (cocotb, cycle-exact vs golden) | **25/25 PASS** (current tree 44/44 both sims) |
| `verif/top` (chip top + translations) | **15/15 PASS** (current tree 49/49 both sims) |

The extra fetch cycle is absolute, so the bit-banged receivers that were
tuned at a heavily scaled `BP = 16` now sample at the bit edge; those tests
run at `BP = 64`. The real bit period is 521, where 4 cycles is <1%.

## Synthesis (LibreLane / Yosys, IHP sg13cmos5l)

| | 3 engines, flop store (measured earlier) | 3 engines, SRAM (this branch) |
|---|---|---|
| Logic area | 1,226,966 um2 | **446,668 um2** |
| Macro area | 0 | 3 x 52,621 = **157,863 um2** |
| Total | 1,226,966 um2 (101.556% of core) | **604,531 um2 (~50%)** |

The SRAM variant fits where the flop variant did not, because each 64-word
store is 2,048 flops replaced by one macro.

## Harden progress

- Lint: off for this variant (`RUN_LINTER = 0`); Verilator cannot find the
  PDK macro model, and the RTL is linted on `main`.
- Floorplan: die 1724.16 x 710.64 um, core 1718.4 x 703.1 um.
- Macro placement: **tight stack**, `e0 (20.16, 20.16)`, `e1 (20.16, 110.40)`,
  `e2 (20.16, 200.64)`, all `FS` — 15.37 um channels, every origin a multiple
  of 0.48 um. Instances `u_top.u_eN.u_store.u_macro`.
- PDN: `pdn_cfg.tcl` + `Project.ExtendPowerStripes` (the reference project's
  IHP-SRAM recipe), `PDN_MACRO_CONNECTIONS` ties **`VDD!`/`VSS!` and
  `VDDARRAY!`/`VSS!`** for all three macros (the array supply was the open
  `PDN-0189`).
- **GRT-0010 root cause (fixed):** the unplaced instance `_32622_` was an
  `sg13cmos5l_IOPadOut16mA` **pad cell that ABC had mapped into the
  netlist** — the IO liberty is read for timing, so technology mapping can
  pick a pad cell for a buffer. It has no legal location, so GlobalPlacement
  died. `EXTRA_EXCLUDED_CELLS = ["sg13cmos5l_IOPad*"]` keeps IO cells out of
  synthesis; GlobalPlacement then passes.
- **DRT-0418 is inherent, not the differentiator (measured).** The macro's
  pins are on Metal2 (track pitch 0.48 um, offset 0) but their x positions are
  not on that grid, so ~30 % of the 244 edge pins have no track through them
  at any origin. Counting track hits per pin: **70.1 % here, 70.5 % for the
  reference project's `1P_256x32` macro**, which routed to 0 violations. The
  warning is therefore expected on this PDK's SRAM LEFs and moving the origin
  cannot remove it.
- **Congestion, measured four ways.** The number that separates a layout that
  routes from one that does not is global-route resource usage (the reference
  project gates at <= 67 %; its routed runs read <= 66.19 %):

  | run | layout | GRT usage (total) | worst layer | DRT pass 0 |
  |---|---|---|---|---|
  | `sram_pnr2` | tight stack, 15.37 um | **64.16 %** | Metal3 83.9 % | **4,417** |
  | `sram_full` | stack, 0.49 um | 55.83 % | Metal3 71.1 % | 15,700 |
  | `sram_full2` | 2 + 1 rows | 66.52 % | Metal3 82.9 % | 57,203 (killed at iter 0; 12,286 was mid-route) |
  | `sram_fs` | `FS`, 85 um channels | 67.92 % | Metal3 89.5 % | 53,288 at 70 % (killed) |

  Spreading the macros (2+1) and enlarging the channels both raised usage and
  raised the violation count, so the tight stack is the layout of record.
- **Pass 0 in the thousands is normal here, not a failure.** The reference
  project's gate allows 45,000 at pass 0 and requires 5,000 by pass 3; its
  runs started at 15k-38k and one shipped **32,674 -> 0**. Judging a layout by
  a pass-0 target in the hundreds was wrong (this document said so once).
- **Decline gate** (`tools/drt_watchdog.sh`): a fixed pass number is the wrong
  test -- this design read 16,197 -> 15,177 -> 5,507 in three passes, so
  "halved by pass 10" would have passed a layout that was still collapsing.
  The gate now stops the flow only when the count has **not fallen over a
  5-pass lookback**, and lets any declining run continue to
  `DRT_OPT_ITERS = 64`. Counts come from the router's own per-pass reports
  (`DRT_SAVE_DRC_REPORT_ITERS = 1`), because the step log is block-buffered.
- **Resuming: a netlist-changing step invalidates the guides.** Resuming from
  `OpenROAD.RepairAntennas` (after a crash) died with
  `[DRT-0218] Guide is not connected to design for net _NNNNN_` because the
  antenna diodes changed the netlist after the guides were written. Resume
  from `OpenROAD.GlobalRouting` instead; the script's header records it.
- **Docker Desktop is the least reliable part of this flow**: `error waiting
  for container: unexpected EOF` (EXIT=125) killed the run three times, at
  global routing and twice in antenna repair. Each restart needs
  `docker info` to come back UP before relaunching.

No GDS yet: the branch is synthesis-clean and test-clean, PnR is the
remaining work.


## Could a fourth engine fit?

Area yes, architecture no (not on this branch):

| Configuration | Area | vs core (1,208,000 um2) |
|---|---|---|
| 2 engines, flop store (shipped) | 712,741 um2 | 58.99% |
| 3 engines, flop store | 1,226,966 um2 | 101.556% (no) |
| 3 engines, SRAM (this branch) | 604,531 um2 | ~50% |
| 4 engines, SRAM (estimate) | ~750,000-800,000 um2 | ~62-66% |

Placement: four 702.83 x 74.87 um macros fit either stacked (300 um of
height, ~79% density for the logic) or in a 2 x 2 grid (150 um of height,
~57% density; 2 x 702.83 = 1406 um of the 1718 um core width).

## Cross-check: the synthesis probe (2026-12-13)

`tools/w1_build.sh --synth` with Yosys 0.71 and the CMOS5L slow liberty
(`sg13cmos5l_stdcell_slow_1p08V_125C.lib`) reproduces the per-engine part of
the decision from the RTL itself:

| Variant | Chip area | Sequential |
|---|---|---|
| Engine + 64×32 program store (behavioural flops) | 269,462.7 um² | 135,111.1 um² (50.1 %) |
| Engine core only (store blackboxed) | 89,171.8 um² | 34,880.0 um² (39.1 %) |

The store therefore costs ~180,291 um² as flops against 52,621 um² for one
`RM_IHPSG13_2P_64x32_c2` macro — **3.4×**. Three cores plus three macros
(3×89,171.8 + 3×52,621 = 425,378 um²) leave ~179 kum² of the 604,531 um²
branch total for the top, host FIFOs and bridge, which is the expected shape.

The blocker is the RTL/toolchain, not area: `route0..3` with source 3 =
host, a 2-bit destination field, a 4-bit `dst_taken`/`br_en`, the `0x40`
register base and the 3-engine pin-mux loop all assume three engines.
A fourth engine needs a fifth source and a 3-bit destination, i.e. wider
bridge/route registers and host-map changes.

