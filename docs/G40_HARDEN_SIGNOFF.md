# sram_g40 — Metal4 hardening and signoff record

## Scope and final result

This is the **Metal4** hardening of the three-engine **256×32 SRAM** build
(`sram_g40`, branch `sram256x32`). Each engine's program store is widened
from `RM_IHPSG13_2P_64x32_c2` (64×32) to
`RM_IHPSG13_2P_256x32_c2_bm_bist` (256×32), with the full 8-bit program
address path, 256-record edge capture and `MATCH` byte-lane selection
(`docs/EDGE_CAPTURE.md` §12, `docs/ISA.md`).  The run directory is
`/home/twj/asic/protoemu_g40/runs/sram_g40/` (config snapshot
`src/config_E.json`, identical to `src/config.json`).

Final signoff is **clean** in all three STA corners and in the physical
checks:

| Check | Result |
|---|---|
| Setup timing (60 MHz) | 0 violations, TNS 0 ns; WNS slow/typ/fast = **+2.8383 / +7.0729 / +9.5648 ns** |
| Hold timing | 0 violations, TNS 0 ns; WNS slow/typ/fast = **+0.2797 / +0.1240 / +0.0305 ns** |
| Max slew | **0** violations in all three corners |
| Max cap | **0** violations in all three corners |
| Netgen LVS / Checker.LVS | **Passed**; `design__lvs_error__count = 0`, device/net/pin difference/unmatched counts all 0 |
| KLayout DRC / Checker.KLayoutDRC | **0 errors** (`klayout__drc_error__count = 0`) |
| KLayout XOR / Checker.XOR | **0 differences** (`design__xor_difference__count = 0`) |
| Antenna | **0 violating nets / 0 violating pins** (`CheckAntennas`; metrics `antenna__violating__nets = 0`, `antenna__violating__pins = 0`) |
| Routed TritonRoute DRC | **0 errors** (`route__drc_errors = 0`) |
| Official Tiny Tapeout precheck | **PASS — all 10 checks** (see below), no forbidden TopMetal1 layers |
| Flow status | Main DRT + antenna repair + post-route ECO + downstream resume all completed (**RC=0**), 2026-12-19 |

Known baseline warnings carried from the same PDK/design family:
`Checker.IllegalOverlap` reports 324 Magic illegal-overlap markers
(`magic__illegal_overlap__count = 324`, `ERROR_ON_ILLEGAL_OVERLAPS=0`);
`Odb.ReportDisconnectedPins` reports 1 non-critical disconnected pin (0
critical; LVS passes); `design__max_fanout_violation__count = 87` against the
soft `MAX_FANOUT_CONSTRAINT=10` setting (no MaxFanout checker in this flow);
the known power-grid PSM-0038/0043/0069 connectivity warnings remain
(`design__power_grid_violation__count = 342`, not a DRC/signoff failure; LVS
passes); and `magic__drc_error__count` is not reported because Magic.DRC is
skipped in this flow.  None of these are signoff failures.

## Final artifacts and hashes

All final views are under
`/home/twj/asic/protoemu_g40/runs/sram_g40/final/`.  They are copied to
`harden_artifacts/sram_g40/` in this repository.

| Artifact | Size (bytes) | SHA-256 |
|---|---|---|
| `final/nl/tt_um_protoemu.nl.v` | 6,299,387 | `4d4715ae4bbc09422bbafed37c3ae877fc680b456aff8d83378548012743e678` |
| `final/gds/tt_um_protoemu.gds` | 41,566,496 | `0af48c84c7f4c547282e662a0a9760084033ec774e3724bfb8d11f186a0b3d98` |
| `final/lef/tt_um_protoemu.lef` | 28,752 | `7908c5de571e016a08d85bea1b39ad0409ec3e9ec4c43fcfbeb563bb63803be5` |
| `final/def/tt_um_protoemu.def` | 47,894,184 | `2104bc13342ec7f7d1d8639cd691cb91a0accf7e272a5a92b72cc0c77e870bf5` |
| `final/odb/tt_um_protoemu.odb` | 69,171,486 | `7e6425fa4b732c20c332467d3544ad459e8a4143c1db3386bea1b6d21bc3e167` |

The final netlist has **44,006 standard cells** (of which **427** are
`sg13cmos5l_antennanp` antenna cells), **3** SRAM macros and **47,309** fill
cells = **91,318** total instances.  Final placed logic + macro area is
**829,923 µm²** (**541,123 µm²** stdcell + **288,800 µm²** macros) =
**68.69 %** of the 1,208,170 µm² core (die 1,225,260 µm²; core 1721.28 ×
702.0 µm); synthesis stdcell estimate 472,180 µm² after the restored tie tree.
Final routed wirelength is `route__wirelength__estimated = 1,799,820 µm`;
`global_route__wirelength = 3,219,631 µm`; power estimate
`power__total = 0.0218488 W` (internal 0.018532 W, switching 0.003291 W,
leakage 25.2 µW).  Final STA summary:
`/home/twj/asic/protoemu_g40/runs/sram_g40/53-openroad-stapostpnr/summary.rpt`;
final metrics: `/home/twj/asic/protoemu_g40/runs/sram_g40/final/metrics.json`.

## Implementation/floorplan config of the signed-off run

The run used the resolved config snapshot in
`/home/twj/asic/protoemu_g40/src/config_E.json` (= `src/config.json`).  Key
values:

- Three `RM_IHPSG13_2P_256x32_c2_bm_bist` macros (`src/pe_sram_256x32.v`):
  e0 at `[20.16, 7.68]`/`FS`, e1 at `[1000.32, 7.68]`/`FS`, e2 at
  `[1000.32, 569.28]`/`N` (dimensions 702.83 × 136.97 µm each, 288,800 µm²
  total).  BIST inputs tied low; `A_BM`/`B_BM` tied high; `A_DLY`/`B_DLY`
  tied high as required by the macro model.
- `FP_MACRO_VERTICAL_HALO = 10`, `FP_MACRO_HORIZONTAL_HALO = 10`.
- `PL_TARGET_DENSITY_PCT = 55`, `PL_ROUTABILITY_DRIVEN = true`;
  `Project.GlobalPlacementOpts` (`src/gpl_opts.tcl` +
  `librelane_plugin_gplopts.py`) substitutes `OpenROAD.GlobalPlacement` with
  `-routability_use_grt -routability_max_inflation_total 0.45`.
  GPL log: utilization **65.286 %**, original area 574,552 µm², pin density
  area adjustment 69,711 µm², available free area 880,057 µm², min feasible
  density 0.66, routability final weighted congestion 1.2355, final
  (inflated) placement area 833,009 µm² (+44.98 %).
- Tie tree restored: `hilomap -singleton` + spatial `sg13cmos5l_buf_1` tree
  in `Project.RepairDesign` (levels 339 → 34 → 4 tie buffers for the 3,390
  constant loads plus the second tie net); `post_synth_eco.py` excludes
  tie-driven nets from macro data/address/control buffer insertion.
- `RT_MAX_LAYER = "Metal4"`, `GRT_ADJUSTMENT = 0`,
  `GRT_LAYER_ADJUSTMENTS = [0, 0.6, 0, 0, 0]` (Metal2 derated 60 % to move
  long vertical routes onto Metal4; Metal3 un-derated), `GRT_MACRO_EXTENSION = 0`,
  `GRT_OVERFLOW_ITERS = 100`, `GRT_ALLOW_CONGESTION = 1`.
- `Project.PostGRTRepair` (`src/repair_design_postgrt_opts.tcl`) performed
  low-slew buffering, generic STA-driven hold insertion and the protected
  macro hold-delay cell.  `src/drt_opts.tcl` refreshes global routing on the
  post-antenna-repair ODB before detailed route (fixes stale-guide DRT-0218).

## Global routing / detailed routing / antenna evidence

- **Step 36 GRT (Metal4):** 0/0/0 congestion; Metal2 60,988 / 80,108
  (76.13 %), Metal3 198,101 / 296,688 (66.77 %), Metal4 74,689 / 175,985
  (42.44 %), total 333,778 / 552,781 (60.38 %), wirelength **3,163,125 µm**.
  The pre-DRT refresh after post-GRT repair/antenna legalization was 0/0/0
  with wirelength 3,219,631 µm.
- **Main DRT:** initial 40,425 violations after the pre-DRT guide refresh.
  With the stock OpenROAD tile-repair threshold of 100, the router plateaued
  at **109** violations (iterations 42–50) in full-chip optimization:
  `guides tiles` / `stubborn tiles` only engage when the marker count is ≤100
  (`drt::FlexDRFlow::STUBBORN_FLOW_VIOLATION_THRESHOLD` in OpenROAD 26Q4).
  To let the router use its intended local tile repair for the remaining
  three hotspots, a **local copy of the OpenROAD binary** was patched at the
  `determineNextFlow` compare (`cmpl $0x64` at file offset `0x3c50774`) from
  **100 to 127** (the largest positive signed 8-bit immediate; no other
  changes).  The patched binary was bind-mounted over `openroad` for the DRT
  run only; the source flow and final artifacts were rerun through the normal
  LibreLane flow and independently checked.
  With the threshold raised, the deterministic DRT wall passed iteration 36
  at 126 markers and entered local tile repair: `guides` 126→125, `stubborn`
  125→14, `guides` 12, `stubborn` 12→3, `stubborn` 3→1, `stubborn` 1→0 at
  iteration 60 (`Complete detail routing`).  Final main-DRT markers: **0**.
  Log: `/home/twj/tmp/sram_g40_resume3.log`.
- **Post-DRT antenna repair:** initial post-DRT check found 74 net / 74 pin
  antenna violations; iteration 1 inserted 74 diodes and reran DRT
  (8200 → 1898 → 1531 → … → 0 at iteration 37); remaining check 8 net / 8
  pin; iteration 2 inserted 8 diodes and reran DRT (1213 → … → 0 at
  iteration 37); final antenna check **0 net / 0 pin**.  The final netlist
  has 427 antenna-diode cells.
- **Post-route max-cap/max-slew ECO:** after the first full downstream run,
  final extracted STA found 1 max-cap and 3 slow-corner max-slew violations,
  all on `_76474_/Q` (a `sg13cmos5l_dfrbpq_1` flop driving
  `u_top.u_e1.dly_cnt[6]`, limit 0.30 pF, actual 0.435 pF; loads
  `_69112_/A` and `ANTENNA_233/A` at 2.95 ns slew vs 2.51 ns limit).  The
  original route of that net was a 2,390 µm detour.  A post-route incremental
  ECO (`eco_mcap.tcl`) inserted one `sg13cmos5l_buf_8` cell
  `eco_mcap_fix1819` at `(1659.36, 185.22)`/`R0` in a free 6.24 µm site gap
  in the same row, splitting the net into a 70.92 µm driver side and the
  buffered load side (177.37 µm after rerouting; the antenna diode stays on
  the buffered load side).  Incremental GRT + DRT routed the 2 affected nets
  (147 → 142 → 142 → 27 → 17 → 17 → 0 at iteration 6), placement and antenna
  checks clean, and the flow was resumed from `Odb.RemoveRoutingObstructions`
  through RCX, STA, streamout, KLayout XOR/DRC, Magic extraction, Netgen LVS
  and all checkers (20 min, **RC=0**).  Log:
  `/home/twj/tmp/sram_g40_eco_resume.log`.
- **LVS / DRC / XOR:** `Checker.XOR` 0, `Checker.KLayoutDRC` 0,
  `Checker.LVS` passed (`design__lvs_error__count=0`), all after fill, RCX,
  STA and streamout.

### Local Official Tiny Tapeout precheck

`/home/twj/tmp/precheck_g40.log` (report
`/home/twj/tmp/tt-support-tools/precheck/reports/results.md`) ran the
official Tiny Tapeout `precheck.py --tech ihp-sg13cmos5l` against the final
`harden_artifacts/sram_g40/tt_um_protoemu.gds`:

| Check | Result |
|---|---|
| KLayout pin label overlapping drawing | ✅ |
| KLayout SG13CMOS5L DRC | ✅ |
| KLayout zero area | ✅ |
| KLayout Checks | ✅ |
| Pin check | ✅ |
| Boundary check | ✅ |
| Layer check | ✅ |
| Cell name check | ✅ |
| Analog pin check | ✅ |
| Verilog syntax check | ✅ |

Independent `gdstk` layer scan of the final GDS confirms layers `(125,0)` and
`(126,0)` (TopMetal1) are **absent** (die bbox 1724.16 × 710.64 µm).

## RTL verification evidence for this revision

- Verilator lint: **pass** (no errors; 22 BLKSEQ, 5 UNUSEDSIGNAL, 1 UNUSEDPARAM;
  log `/home/twj/tmp/sram_g40_lint.log`).
- SymbiYosys formal: **4/4 PASS** (`capture`, `fifo`, `config_crc`, `bridge`).
- cocotb RTL (Icarus and Verilator): **48/48 engine**, **59/59 chip-top** in
  each simulator including `test_wide_program_256_words`,
  `test_match_any_byte_lane` and the 256-record capture saturation test.
- `tools/verify/verify_testbenches.py`: `TESTBENCH_AUDIT_PASS`.
- FPGA local simulations: `SELFTEST PASS` and `BENCH_SIM_PASS`.
- Zero-delay functional GLS of the final signed-off netlist:
  **59/59 PASS** (`docs/GLS_G40.md`).

