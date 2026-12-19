# SRAM three-engine configuration — current build and signoff

> **Status:** current configuration (implemented in `src/config.json`).
> **Signed off:** `sram_g40` (Metal4), 2026-12-19 — all required signoff
> checks clear and official Tiny Tapeout precheck 10/10 passing (see
> `docs/G40_HARDEN_SIGNOFF.md`, `docs/GLS_G40.md`).
> **Earlier records:** `sram_g39` / `sram_vD` (64×32, Metal4, 2026-12-17;
> `docs/G39_HARDEN_SIGNOFF.md`, `docs/GLS_G39.md`).
> **Earlier records:** `sram_vC` (TopMetal1, superseded because TT precheck
> rejects TopMetal1; `docs/GLS_VC.md`, `docs/STA_VC.md`, `docs/SDF_VC.md`),
> `sram_g38` (2026-12-16, three-engine SRAM, GLS 49/49),
> and the Week-4 two-engine flop harden (`docs/W4_PROGRESS.md`, 712,741 µm² =
> 58.99 %, WNS +1.2463 ns), kept as history. Documentation map and
> configuration table: `docs/INDEX.md`.

## What the configuration is

- **Three engine slices** (`u_top.u_e0`, `u_top.u_e1`, `u_top.u_e2`), each
  with an independent 256-word program, configuration registers and pin maps.
- **Program store:** one IHP two-port SRAM macro
  `RM_IHPSG13_2P_256x32_c2_bm_bist` per engine (256 × 32 bits; BIST tied low,
  `A_BM`/`B_BM` tied high) instead of 2,048 flops.  Port A fetches; port B
  loads from the host and prefetches the chain successor; the full 8-bit
  fetch/load/prefetch address path is used.
- **Tie tree:** `hilomap -singleton` plus the spatially ordered
  `sg13cmos5l_buf_1` buffer tree (fanout 10) in `Project.RepairDesign`;
  `post_synth_eco.py` leaves tie-driven nets out of macro buffering.
- **MATCH byte lanes:** `MATCH` uses `IMM[0]` for ISR/OSR and `IMM[2:1]` for
  byte lane 0..3 (old IMM=0/1 keep lane 0).
- **Fetch pipeline:** a synchronous store costs one fetch stage: `S_FETCH`
  issues the read, `S_FETCH2` latches it, `S_EXEC` runs. `tools/golden.py`
  models the same `FETCH2` state.
- **FIFOs:** 8 bytes TX/RX per engine and 8 bytes host TX/RX
  (`FIFO_DEPTH = HOST_DEPTH = 8` in `src/pe_top.v`).
- **Bridge:** 4 sources (3 engine RX FIFOs + host TX) × 4 destinations
  (3 engine TX FIFOs + host RX); one route per source, one destination per
  route (`ROUTE0..3`, `BRIDGE_EN`).
- **Edge capture:** engine 2's 256×32 SRAM is reused as the 256-record stop-on-full
  capture buffer while that engine is halted (`docs/EDGE_CAPTURE.md`); the
  9-bit count is `CAP_STATUS[6:0]` plus `CAP_STATUS[11:10]`.
- **USB packet chaining:** `prog[pc+1]` is read in `S_FETCH2` and
  `prog[pc+2]` is prefetched into `pf_next`, so the chained bit grid does not
  stretch.

## Synthesis (Yosys / LibreLane, IHP sg13cmos5l)

| Configuration | Engines | Logic area | Macro area | Total | vs core (1,208,170 µm²) |
|---|---|---|---|---|---|
| 3 engines, flop store (measured earlier) | 3 | 1,226,966 µm² | — | 1,226,966 µm² | 101.56 % (does not fit) |
| 3 engines, SRAM — Yosys synthesis estimate (2026-12-13) | 3 | 446,668 µm² | 157,863 µm² (3 × 52,621) | **604,531 µm²** | ≈50.0 % |
| 3 engines, SRAM — Yosys synthesis estimate (`sram_g39`, 2026-12-17) | 3 | 490,279 µm² | 157,863 µm² (3 × 52,621) | **490,279 µm²** | ≈40.6 % |
| **3 engines, SRAM — final routed placement (`sram_g39` / `sram_vD`, Metal4)** | 3 | **555,281 µm²** stdcell | **157,863 µm²** (3 macros) | **713,144 µm²** | **59.02 %** |
| 3 engines, SRAM — previous final routed placement (`sram_g38`) | 3 | 547,421 µm² stdcell | 157,863 µm² (3 macros) | 705,284 µm² | 58.38 % |

The `sram_g39`/`sram_vD` placed area reported by the signoff run
(`runs/sram_vD/final/metrics.json`) is **713,144 µm² = 59.02 %** of the
1,208,170 µm² core (555,281 µm² stdcell + 157,863 µm² macros; 46,358 stdcell
instances including 326 antenna cells, 3 macros; 48,823 fill cells). The earlier `sram_g38` synthesis estimate was
604,531 µm² before its post-synthesis ECO, hold-delay cells, buffers and
antenna cells; its placed area was 705,284 µm² = 58.38 %.

Each 256-word store replaces 8,192 flops with one 256×32 macro.  The
signed-off `sram_g40` route places three `RM_IHPSG13_2P_256x32_c2_bm_bist`
macros (288,800 µm² total) with the final stdcell area 541,123 µm², for
**829,923 µm² = 68.69 %** of the core; synthesis stdcell estimate 472,180 µm².

## Verification

Current counts (re-run from the verified tree; commands in `verif/README.md`):

| Suite | Result |
|---|---|
| `verif/engine` (cocotb, cycle-exact vs `tools/golden.py`) | **48/48** on Icarus, **48/48** on Verilator |
| `verif/top` (chip top, bridge matrix, capture, inference, rate/pair/sticky tests) | **59/59** on Icarus, **59/59** on Verilator |
| `verif/rustdv_tb` (rustdv 0.3 UVM-analog testbench, Icarus VPI) | **4/4** test components, **85 scoreboarded transactions** |
| `verif/marlin_stress` (Marlin 0.21.1 direct-Verilator stress) | **7/7** tests, **4,932** randomized cases + 19 sticky checks + 2 smoke |
| `verif/formal` (SymbiYosys k-induction) | **4/4** (`capture`, `fifo`, `config_crc`, `bridge`) |
| Verilator lint + mutation | lint gate passes; **35/35** mutants killed across 7 scripts |

The extra fetch cycle is absolute, so the bit-banged receivers tuned at a
heavily scaled `BP = 16` in early tests now run at `BP = 64`; the real bit
period is 521, where 4 cycles is <1 %. Snapshot counts in dated week records
and earlier sections of `docs/DRT_CONVERGENCE.md` (e.g. 25/25, 15/15) are
historical.

## Final harden — `sram_g40` Metal4 (2026-12-19)

Flow: LibreLane `3.1.0.dev8`, Tiny Tapeout IHP CMOS5L, 8×4 tiles, target
60 MHz, `RT_MAX_LAYER = Metal4`.  Final artifacts: `harden_artifacts/sram_g40/`
and `/home/twj/asic/protoemu_g40/runs/sram_g40/final/`.  Full evidence:
`docs/G40_HARDEN_SIGNOFF.md`.

| Check | Result |
|---|---|
| Die / core | 1,724.16 × 710.64 µm (1,225,260 µm²) / 1,208,170 µm² |
| Top routing layer | **Metal4 only** — no TopMetal1 (125,0)/(126,0) layers |
| Macros | 3 × `RM_IHPSG13_2P_256x32_c2_bm_bist` at [20.16,7.68] FS, [1000.32,7.68] FS, [1000.32,569.28] N; halos 10/10 |
| Placement | `Project.GlobalPlacementOpts` (GRT routability), GPL utilization 65.286 %, min density 0.66, GRT `M2/M3/M4` adjustments `[0,0.6,0,0,0]`; GRT congestion 0/0/0 |
| Routed DRC / KLayout DRC / XOR / LVS / antenna | 0 / 0 / 0 / clear / 0 nets 0 pins |
| Setup WNS slow/typ/fast | **+2.8383 / +7.0729 / +9.5648 ns** (TNS 0) |
| Hold WNS slow/typ/fast | **+0.2797 / +0.1240 / +0.0305 ns** (TNS 0) |
| Max slew / max cap | **0 / 0** violations all corners |
| Final area | **829,923 µm² = 68.69 %** (541,123 µm² stdcell + 288,800 µm² macros; 44,006 stdcell incl. 427 antenna cells, 3 macros, 47,309 fill = 91,318 instances) |
| Gate-level verification | Zero-delay functional GLS **59/59** (`docs/GLS_G40.md`) |
| Official Tiny Tapeout precheck | **PASS 10/10** |

### `sram_g40` implementation notes

- Main DRT initial violations 40,425 after pre-DRT guide refresh; it
  plateaued at 109 above OpenROAD's stock 100-marker tile-repair threshold.
  A local OpenROAD copy with `STUBBORN_FLOW_VIOLATION_THRESHOLD` patched
  100 → 127 (one byte in `determineNextFlow`) entered local tile repair
  at 126 markers and reached 0 at iteration 60 (iterations 36-60:
  guides/stubborn 126→125→14→12→3→1→0).  The patched binary was used only
  for routing; all signoff checks are independent KLayout/Magic/Netgen/
  OpenROAD reports.
- Post-DRT antenna repair inserted 74 then 8 diodes (DRT reruns closed to 0
  each time); final antenna check 0 nets / 0 pins; 427 antenna cells in
  the final netlist.
- Post-route incremental ECO inserted one `sg13cmos5l_buf_8`
  `eco_mcap_fix1819` at (1659.36,185.22) R0 on
  `u_top.u_e1.dly_cnt[6]` (split driver side 70.92 µm / load side 177.37 µm)
  removing the only max-cap (0.435 pF vs 0.30) and max-slew (3 slow pins)
  violations; downstream flow resumed from `Odb.RemoveRoutingObstructions`.

Historical `sram_g39` / `sram_vD` (64×32, Metal4, 2026-12-17) records remain in
`docs/G39_HARDEN_SIGNOFF.md` and `docs/GLS_G39.md`.

## Previous harden — `sram_g38` (2026-12-16)

Flow and artifacts: `~/asic/protoemu/runs/sram_g38/final/{gds,lef,def,odb,metrics.json}`.
Final routed area 705,284 µm² = 58.38 % (547,421 µm² stdcell + 157,863 µm²
macros); setup WNS **+2.7034 / +6.6164 / +8.9377 ns** slow/typ/fast; hold WNS
**+0.1592 / +0.1248 / +0.0378 ns**; 0 violations; KLayout DRC/XOR 0; Netgen
LVS clear; antenna 0/0; zero-delay GLS 49/49 (`docs/GLS_G38.md`); SDF smoke
`docs/SDF_G38.md`; 324 Magic illegal overlaps, 321 non-critical disconnected
pins, 342 PSM baseline checks.

## Floorplan and routing history (summary)

- **Current floorplan for `sram_g39`/`sram_vD` (Metal4):** e0 `(20.16, 20.16)` `FS`
  and e1 `(1000.32, 20.16)` `FS` stay at the bottom corners; e2 moved to
  top-right **`(1000.32, 600.0)` orientation `N`** (pins face down into open
  rows). `FP_MACRO_VERTICAL_HALO = 43`, `FP_MACRO_HORIZONTAL_HALO = 10`,
  stock `OpenROAD.GlobalPlacement` with RUDY routability, `GRT_LAYER_ADJUSTMENTS
  = [0, 0.1, 0.1, 0, 0]`, `GRT_ADJUSTMENT = 0.0`, `GRT_OVERFLOW_ITERS = 100`,
  `RT_MAX_LAYER = Metal4`, `SYNTH_STRATEGY = "AREA 3"`,
  `CLOCK_UNCERTAINTY_CONSTRAINT = 0.1`, hold margins 0,
  `DRT_OPT_ITERS = 64`, `DRT_ANTENNA_REPAIR_ITERS = 10`,
  `DRT_EXTRA_ARGS = "-min_access_points 1 -clean_patches"`.
  `src/config.json` comments carry the exact rationale for every knob. The
  g39 top-right e2 placement removes the mid-left macro split that caused
  macro-crossing GRT congestion in earlier g39 probes.
- **Previous `sram_g38` floorplan (adopted in `sram_g12`):** macro layout
  **2 + 1**, all pin faces looking into open cell area, all `FS`:
  `e0 (20.16, 20.16)`, `e1 (1000.32, 20.16)`, `e2 (20.16, 300.00)`, with
  halo 43/10 and the same GRT/DRT settings. Kept as the previous signoff
  record.
- **Earlier tight-stack experiments (2026-12-13, superseded):** placing the
  three macros directly adjacent (15.37 µm gaps) had lower pass-0 DRT counts
  only before the larger RTL; after CRC-32, programmable stuff threshold and
  edge capture were added, cell-area congestion and guide crossings dominated.
  The 2 + 1 floorplan with wider channels was adopted in `g12` and kept.
  Historical numbers in the table below are kept as a record of that search.

  | run (early experiment) | layout | GRT usage (total) | worst layer | DRT pass 0 |
  |---|---|---|---|---|
  | `sram_pnr2` | tight stack, 15.37 µm | 64.16 % | Metal3 83.9 % | 4,417 |
  | `sram_full` | stack, 0.49 µm | 55.83 % | Metal3 71.1 % | 15,700 |
  | `sram_full2` | 2 + 1 rows | 66.52 % | Metal3 82.9 % | 57,203 (killed at iter 0) |
  | `sram_fs` | `FS`, 85 µm channels | 67.92 % | Metal3 89.5 % | 53,288 at 70 % (killed) |

- **GRT-0010 root cause (fixed):** the unplaced instance `_32622_` was an
  `sg13cmos5l_IOPadOut16mA` pad cell that ABC mapped into the netlist (the IO
  liberty is read for timing). `EXTRA_EXCLUDED_CELLS = ["sg13cmos5l_IOPad*"]`
  keeps IO cells out of synthesis.
- **DRT-0418 is inherent, not the differentiator (measured):** the macro's
  pins are on Metal2 (track pitch 0.48 µm, offset 0) but their x positions are
  not on that grid, so ~30 % of the 244 edge pins have no track through them at
  any origin. Track hits per pin: **70.1 % here, 70.5 % for the reference
  project's `1P_256x32` macro**, which routed to 0 violations. The warning is
  expected on this PDK's SRAM LEFs and moving the origin cannot remove it.
- **Pass 0 in the thousands is normal here.** The reference project's runs
  started at 15k–38k and one shipped 32,674 → 0; judging a layout by a pass-0
  target in the hundreds was wrong. A fixed pass-number gate is also wrong:
  the per-pass decline gate in `tools/drt_watchdog.sh` stops only when the
  count has not fallen over a 5-pass lookback. Counts come from the router's
  own per-pass reports (`DRT_SAVE_DRC_REPORT_ITERS = 1`), not the block-buffered
  step log.
- **Resuming: a netlist-changing step invalidates the guides.** Resuming from
  `OpenROAD.RepairAntennas` died with
  `[DRT-0218] Guide is not connected to design for net _NNNNN_` because
  antenna diodes changed the netlist after guides were written; resume from
  `OpenROAD.GlobalRouting` (or later, when the netlist is unchanged) instead.
  `run_harden.sh` documents the `HARDEN_RESUME=1` path.
- **Docker Desktop was the least reliable part of the flow**: container EOF
  exits killed runs at global routing and in antenna repair; `sram_g38` was
  recovered from the completed `drt-run-3` ODB during antenna iteration 4 and
  resumed from `Odb.RemoveRoutingObstructions` through signoff.
- **Final RTL/timing fixes (g33–g38):** post-synthesis and post-GRT low-slew
  buffering, macro-pin buffer placement, LVS port-net rename, 116 targeted
  hold-delay cells, `_09447_` driver upsized to `buf_4`, and four next-worst
  slew nets force-buffered. Details and pass curves: `docs/DRT_CONVERGENCE.md`
  §18.21–18.28.

## Could a fourth engine fit?

Area is not the blocker; the RTL/toolchain is (not implemented):

| Configuration | Area | vs core (1,208,170 µm²) |
|---|---|---|
| 2 engines, flop store (Week-4 record) | 712,741 µm² | 58.99 % |
| 3 engines, flop store (synthesis) | 1,226,966 µm² | 101.56 % (does not fit) |
| **3 engines, SRAM (current, `sram_g38` final routed)** | **705,284 µm²** | **58.38 %** |
| 4 engines, SRAM (estimate, not built) | ~750,000–800,000 µm² | ~62–66 % |

Four 702.83 × 74.87 µm macros would fit either stacked (300 µm of height,
~79 % density for the logic) or in a 2 × 2 grid (150 µm of height, ~57 %
density; 2 × 702.83 = 1406 µm of the 1718 µm core width). The blocker is that
`route0..3` with source 3 = host, a 2-bit destination field, a 4-bit
`dst_taken`/`br_en`, the `0x40` register base and the 3-engine pin-mux loop
all assume three engines. A fourth engine needs a fifth source and a 3-bit
destination, i.e. wider bridge/route registers and host-map changes.

## Cross-check: the synthesis probe (2026-12-13)

`tools/w1_build.sh --synth` with Yosys and the CMOS5L slow liberty
(`sg13cmos5l_stdcell_slow_1p08V_125C.lib`) reproduces the per-engine part of
the decision from the RTL itself:

| Variant | Chip area | Sequential |
|---|---|---|
| Engine + 64×32 program store (behavioural flops) | 269,462.7 µm² | 135,111.1 µm² (50.1 %) |
| Engine core only (store blackboxed) | 89,171.8 µm² | 34,880.0 µm² (39.1 %) |

The store therefore costs ~180,291 µm² as flops against 52,621 µm² for one
`RM_IHPSG13_2P_64x32_c2` macro — **3.4×**. Three cores plus three macros
(3 × 89,171.8 + 3 × 52,621 = 425,378 µm²) leave ~179 kµm² of the 604,531 µm²
synthesis estimate for the top, host FIFOs and bridge, which is the expected
shape (final routed area, including ECO buffers and hold cells, is 705,284 µm²
above).
