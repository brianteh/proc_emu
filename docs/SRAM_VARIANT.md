# SRAM three-engine variant — status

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

## Verification (both suites green)

| Suite | Result |
|---|---|
| `verif/engine` (cocotb, cycle-exact vs golden) | **25/25 PASS** |
| `verif/top` (chip top + translations) | **15/15 PASS** |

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
- Macro placement: three macros at (400, 120/250/380) FS, instances
  `u_top.u_eN.u_store.u_macro`.
- PDN: `pdn_cfg.tcl` + `Project.ExtendPowerStripes` (the reference
  project's IHP-SRAM recipe), `PDN_MACRO_CONNECTIONS` set for all three.
- **Current blocker:** `OpenROAD.GlobalPlacement` fails with
  `[GRT-0010] Instance _32622_ is not placed`, inside OpenROAD's
  routability-driven Nesterov iteration (`GPL-0040`), with
  `PL_TARGET_DENSITY_PCT` 40, 55 and 80. The three 702.83 x 74.87 um
  macros at FS orientation occupy three full-width row bands (the macro is
  exactly the core's width), so roughly a third of the core height is
  unavailable to the placer.
- **Rotating the macros does not work:** a 90-degree orientation (W) makes
  the footprint 75 x 703 um and frees the rows, but the reference PDN
  recipe's `Project.ExtendPowerStripes` assumes the macro's column
  direction; the power-grid check then fails (`PSM-0069` on VPWR/VGND)
  and the flow stops at GeneratePDN.
- **Next levers:** use the narrower `RM_IHPSG13_1P_64x16_c2` macro (two
  per engine, 40 words each bank) so a row band is not fully blocked;
  or keep one 64x32 per engine and give the placer a real region/halo
  (`PL_MACRO_HALO`, `MACRO_PLACEMENT`) so cells are never assigned to a
  blocked row; or extend the PDN step to handle a rotated macro.

No GDS yet: the branch is synthesis-clean and test-clean, PnR is the
remaining work.
