# sram_g39 — hardening and signoff record

## Scope and final result

This is the fresh hardening of the post-sram_g38 RTL increment (USB low-speed
pair mode + host-visible sticky overflow flags; RTL baseline commit
`ab84515`).  The signed-off run tag is **`sram_vC`** under
`/home/twj/asic/protoemu_g39/runs/sram_vC/`.  It is the final **sram_g39**
signoff artifact; it is not a reuse of the sram_g38 netlist.

Final signoff is **clean** in all three STA corners and in physical checks:

| Check | Result |
|---|---|
| Setup timing | 0 violations, TNS 0 ns; WNS slow/typ/fast = **+5.1474 / +8.0918 / +9.8377 ns** |
| Hold timing | 0 violations, TNS 0 ns; WNS slow/typ/fast = **+0.1718 / +0.1002 / +0.0370 ns** |
| Max slew | **0** violations in all three corners |
| Max cap | **0** violations in all three corners |
| Netgen LVS / Checker.LVS | **Passed**; error 0, device/net/pin difference 0, unmatched device/net/pin 0 |
| KLayout DRC / Checker.KLayoutDRC | **0 errors** |
| KLayout XOR / Checker.XOR | **0 differences** |
| Antenna | **0 violating nets / 0 violating pins** (`OpenROAD.CheckAntennas-1` and `Checker.TrDRC` clean) |
| Routed TritonRoute DRC | **0 errors** (`route__drc_errors = 0`) |
| Flow status | LibreLane resume flow completed with **RC=0** on 2026-12-17 |

Known flow warnings carried from the same PDK/design baseline as sram_g38:
`Checker.IllegalOverlap` reports 324 Magic illegal-overlap markers (identical
to sram_g38; `ERROR_ON_ILLEGAL_OVERLAPS=0`), `Checker.PowerGridViolations`
reports 342 OpenROAD PSM warnings (same PDK macro-grid class as sram_g38;
Netgen LVS passes), and there is 1 non-critical disconnected pin (0 critical;
sram_g38 had 321 disconnected pins / 0 critical).  These are not signoff
failures in this flow.

## Final artifacts and hashes

All final views are under
`/home/twj/asic/protoemu_g39/runs/sram_vC/final/`.

| Artifact | Size (bytes) | SHA-256 |
|---|---|---|
| `final/nl/tt_um_protoemu.nl.v` | 6,496,904 | `5356e2dc26a90576793c153d54fe028e61cf2f319b4d5049d5b3d8f24fc7df6a` |
| `final/gds/tt_um_protoemu.gds` | 41,034,740 | `d51b92add86fdf438303dcc63624bb21f0847902d45326b8bab0fa245945d611` |
| `final/def/tt_um_protoemu.def` | 47,825,245 | `c5197bcad3aa4b08ec0edaef636b50723f59462c1134188b58d5dc001f23201c` |
| `final/lef/tt_um_protoemu.lef` | 28,729 | `9365d91adb6e92bc45fc3b67456babfd8c46d202f5c39c1ac8572b505ca7b29f` |

The final netlist contains the post-route ECO delay cell `eco_hold_fix4644`
(one `sg13cmos5l_dlygate4sd3_1` instance, netlist line 230545).  Final STA
summary: `/home/twj/asic/protoemu_g39/runs/sram_vC/97-openroad-stapostpnr/summary.rpt`;
final metrics: `/home/twj/asic/protoemu_g39/runs/sram_vC/final/metrics.json`.

## Implementation/floorplan config of the signed-off run

The run used the resolved config snapshot in
`/home/twj/asic/protoemu_g39/src/config_C.json` (equivalent to the shared
`src/config.json` plus the normal design/user defaults, after the changes in
this commit).  Key values:

- Macro `u_top.u_e2.u_store.u_macro` moved from `[20.16, 300.0]`/`FS` to
  top-right `[1000.32, 600.0]`/`N` (pins face down into open rows).  This
  removes the mid-left macro that split combinational logic and caused
  macro-crossing GRT guides.
- `FP_MACRO_VERTICAL_HALO = 43`, `FP_MACRO_HORIZONTAL_HALO = 10`.
- Stock `OpenROAD.GlobalPlacement` with routability-driven RUDY placement
  (`PL_ROUTABILITY_DRIVEN=true`); `GRT_LAYER_ADJUSTMENTS = [0, 0.1, 0.1, 0, 0]`,
  `GRT_ADJUSTMENT=0`, `GRT_OVERFLOW_ITERS=100`, `RT_MAX_LAYER=TopMetal1`.
- `Project.PostGRTRepair` generic g39 script
  (`src/repair_design_postgrt_opts.tcl`): margin resize, low-slew buffers,
  and generic STA-driven hold insertion.
- `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER = true` retained; shared store was
  not used (proposal only).

GPL on this run: free area **901,930.98 um²**, placed cell area
**700,361.67 um²**, final HPWL **1,773,848.50 um**.  Post-GRT repair:
3 `inv_1 -> inv_2` upsizes, 82 candidate nets -> **82 low-slew buffers**,
**167 delay cells on 111 endpoints (0 skipped)**; final pre-route cell count
**46,035**, cell area **711,372.58 um²**.

## Global routing / detailed routing / antenna evidence

- **Step 36 GRT:** total congestion **0 / 0 / 0** (max H / max V / total),
  resource 784,115, demand 313,574 (39.99 %), wirelength **2,964,088 um**.
- **Step 38 final post-GRT GRT:** total congestion **0 / 0 / 0**, demand
  314,083 (40.06 %), wirelength **2,970,568 um**; by layer:
  Metal2 111,375 (50.42 %), Metal3 166,909 (55.84 %), Metal4 17,485 (8.76 %),
  TopMetal1 18,314 (28.26 %), all Max H/V sheets 0/0/0.
- **Main DRT (`Project.DetailedRouting`):** convergence sequence
  `55985 -> 26588 -> 24757 -> 14499 -> 11400 -> 9809 -> 8609 -> 7738 -> 6894
  -> 6075 -> 3015 -> 987 -> 707 -> 487 -> 339 -> 237 -> 210 -> 210 -> 13 ->
  2 -> 1 -> 0`; main detailed-route runtime **6,843.50 s**.
- **Post-DRT antenna repair:** initial check **73 net / 78 pin**; iteration 1
  reduced to **8 / 8** (4,150.91 s), iteration 2 to **1 / 1** (2,808.04 s),
  iteration 3 to **0 / 0** (933.73 s). Final `OpenROAD.CheckAntennas-1`:
  0 net / 0 pin; `Checker.TrDRC` clean.
- Flow log: `/home/twj/tmp/sram_vC_full.log`; flow directory:
  `/home/twj/asic/protoemu_g39/runs/sram_vC/`.

## Post-route hold ECO (why there is a second pass)

The first full physical flow completed all DRC/XOR/LVS/antenna/slew/cap
checks and setup, but final fast-corner STA found **one hold violation**:

- Path: `_77502_/Q -> u_top.u_e1.u_store.u_macro/B_WEN`
- Fast-corner WNS/TNS: **-0.014063 ns** (typ +0.0977 ns, slow +0.1676 ns)
- Pre-ECO summary:
  `/home/twj/asic/protoemu_g39/runs/sram_vC/53-openroad-stapostpnr/summary.rpt`
  and `nom_fast_1p32V_m40C/violator_list.rpt`.

The violating data path passed through `hold4353/X -> net4352 ->
eco_buf_1192/A`, and the macro pin is driven by `eco_buf_1192/X` through
`eco_net_1191`.  The verified incremental post-route ECO script is
`src/eco_hold_postroute.tcl`.  It operates on the routed pre-fill ODB
(step 46), inside an OpenROAD incremental global-route bracket:

1. `global_route -start_incremental -allow_congestion -congestion_iterations 100`
2. `insert_buffer -buffer_cell sg13cmos5l_dlygate4sd3_1` on `net4352` at
   `eco_buf_1192/A` (new cell `eco_hold_fix4644`, placed in a legal free row
   site at `(1320.48, 154.98) um`, R0; net split creates
   `eco_hold_fix_net4643`)
3. `global_route -end_incremental -allow_congestion -congestion_iterations 100`
4. `detailed_route -droute_end_iter 64 -or_seed 42 -verbose 1
   -min_access_points 1 -clean_patches`

ECO result: incremental detailed route **344.41 s**, **0 DRC violations**,
`check_placement` clean, `check_antennas` **0/0**.  The pre-ECO run directory
was then resumed from `OpenROAD.FillInsertion` with this ECO ODB as the
pre-fill state (`/home/twj/tmp/sram_vC_eco2_resume.log`, exit **RC=0**,
19m44s wall stage 81/81 complete), regenerating fill, RCX/SPEF, all three
STA corners, streamouts, KLayout XOR/DRC, Magic extraction, Netgen LVS, and
all final checkers.  Post-ECO final fast-corner hold WNS is **+0.036964 ns**
(0 violations, TNS 0); all other signoff results remained clean.

## Notes for future reproductions

- In LibreLane, `--from OpenROAD.FillInsertion` on an existing run directory
  reuses the last saved flow state as its input; ECO ODB replacement must be
  applied to the ODB path recorded by that last state.  The actual final
  ECO/resume logs are `/home/twj/tmp/sram_vC_eco2_resume.log` and
  `/home/twj/tmp/eco_hold/eco.log`.
- Gate-level zero-delay simulation for this final netlist is recorded in
  `docs/GLS_G39.md`.
- GPU/DREAMPlace trial details and the decision not to use it in the
  final signoff netlist are in `docs/GPU_G39_EXPERIMENT.md`.
