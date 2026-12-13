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
- **GRT-0010 root cause (fixed):** the unplaced instance `_32622_` was an
  `sg13cmos5l_IOPadOut16mA` **pad cell that ABC had mapped into the
  netlist** — the IO liberty is read for timing, so technology mapping can
  pick a pad cell for a buffer. It has no legal location, so GlobalPlacement
  died. `EXTRA_EXCLUDED_CELLS = ["sg13cmos5l_IOPad*"]` keeps IO cells out of
  synthesis; GlobalPlacement then passes.
- **DRT-0418 (fixed):** the macro's pins are on **Metal2**, whose tracks are
  offset 0, pitch **0.48 um**. Macro origins at (20, 110, 200) are off that
  grid, so every pin reported "no pins on routing grid". Origins are now
  multiples of 0.48: `(20.16, 20.16)`, `(20.16, 95.52)`,
  `(20.16, 170.88)`, with ~0.5 um between rows.
- **Routing:** the first unaligned attempt reached 4189 violations; the
  aligned full flow is running (4 threads, routability-driven off).
- **Next levers if DRT still does not converge:** reduce `DRT_OPT_ITERS`,
  raise the gap between macro rows, or switch to the two 64x16 macros per
  engine so no row is fully blocked.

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

The blocker is the RTL/toolchain, not area: `route0..3` with source 3 =
host, a 2-bit destination field, a 4-bit `dst_taken`/`br_en`, the `0x40`
register base and the 3-engine pin-mux loop all assume three engines.
A fourth engine needs a fifth source and a 3-bit destination, i.e. wider
bridge/route registers and host-map changes.

