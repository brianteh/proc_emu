# sram_g39 — Metal4 hardening and signoff record

## Scope and final result

This is the final **Metal4** hardening of the three-engine SRAM build
(`sram_g39`).  The earlier `sram_vC` run was signed off locally on TopMetal1,
but Tiny Tapeout IHP SG13CMOS5L reserves TopMetal1 (and TopVia1) for the
chip-level power grid: the official precheck rejects GDS layers `(125,0)` and
`(126,0)` as forbidden TopMetal1 layers.  The submission GDS is therefore the
fresh Metal4 hardening run **`sram_vD`** under
`/home/twj/asic/protoemu_g39/runs/sram_vD/` (config snapshot
`src/config_D.json`: identical to `config_C.json` except
`RT_MAX_LAYER = "Metal4"`).  The final GDS contains no TopMetal1 shapes
(verified by `gdstk`: layers `(125,0)` and `(126,0)` absent).

Final signoff is **clean** in all three STA corners and in physical checks:

| Check | Result |
|---|---|
| Setup timing | 0 violations, TNS 0 ns; WNS slow/typ/fast = **+3.6863 / +7.2474 / +9.2197 ns** |
| Hold timing | 0 violations, TNS 0 ns; WNS slow/typ/fast = **+0.3213 / +0.1676 / +0.0803 ns** |
| Max slew | **0** violations in all three corners |
| Max cap | **0** violations in all three corners |
| Netgen LVS / Checker.LVS | **Passed**; error 0, device/net/pin difference 0, unmatched device/net/pin 0 |
| KLayout DRC / Checker.KLayoutDRC | **0 errors** (full IHP-SG13CMOS5L runset, `klayout__drc_error__count = 0`) |
| KLayout XOR / Checker.XOR | **0 differences** (`design__xor_difference__count = 0`) |
| Antenna | **0 violating nets / 0 violating pins** (`CheckAntennas`; final antenna frame `0 / 0`) |
| Routed TritonRoute DRC | **0 errors** (`route__drc_errors = 0`) |
| Official Tiny Tapeout precheck | **PASS — see "Tiny Tapeout precheck" below** |
| Flow status | LibreLane resume flow completed with **RC=0** on 2026-12-17 |

Known baseline warnings carried from the same PDK/design family:
`Checker.IllegalOverlap` reports 324 Magic illegal-overlap markers
(`magic__illegal_overlap__count = 324`, `ERROR_ON_ILLEGAL_OVERLAPS=0`), and
`Odb.ReportDisconnectedPins` reports 257 non-critical disconnected pins
(0 critical; these are antenna-diode / macro-side pins, and Netgen LVS passes).
These are not signoff failures in this flow.

## Final artifacts and hashes

All final views are under
`/home/twj/asic/protoemu_g39/runs/sram_vD/final/`.

| Artifact | Size (bytes) | SHA-256 |
|---|---|---|
| `final/nl/tt_um_protoemu.nl.v` | 6,438,041 | `feac97189ec959bf68722594107185543d9444f76e61a1f15880bddcf471a295` |
| `final/gds/tt_um_protoemu.gds` | 42,373,868 | `78ee2ffd33b23d6a828cd16ad06816cc37bcc967b3fa9cf54a403d54e987bb6f` |
| `final/def/tt_um_protoemu.def` | 49,073,112 | `2ac3a7e649ad3d2befd370fc6b2f0c3b2cea28df038f71ad35831841a38d1f8b` |
| `final/lef/tt_um_protoemu.lef` | 28,659 | `60de8f9c9948daaecb3041abec9a1c7f54e2b155e605d09f31d0f7fbc6321c15` |
| `final/odb/tt_um_protoemu.odb` | 69,776,117 | `366154efff92f29d6e164273dbcba6592f50aea6be50395106f041a0970158f0` |

The final netlist has 46,358 standard cells (including 326 antenna cells),
3 SRAM macros and 48,823 fill cells (95,184 total instances).  Final placed
logic + macro area is **713,144 µm²** (555,281 µm² stdcell + 157,863 µm²
macros) = **59.02 %** of the 1,208,170 µm² core.  Final routed wirelength is
`route__wirelength__estimated = 1,838,700 µm` (GRT
`global_route__wirelength = 3,118,017 µm`).  Final STA summary:
`/home/twj/asic/protoemu_g39/runs/sram_vD/52-openroad-stapostpnr/summary.rpt`;
final metrics: `/home/twj/asic/protoemu_g39/runs/sram_vD/final/metrics.json`.

## Implementation/floorplan config of the signed-off run

The run used the resolved config snapshot in
`/home/twj/asic/protoemu_g39/src/config_D.json` = `src/config_C.json` with
`RT_MAX_LAYER: "Metal4"` (shared `src/config.json` updated to the same).  Key
values:

- Macro `u_top.u_e2.u_store.u_macro` at top-right
  `[1000.32, 600.0]`/`N` (pins face down into open rows); e0 and e1 remain at
  the bottom corners.
- `FP_MACRO_VERTICAL_HALO = 43`, `FP_MACRO_HORIZONTAL_HALO = 10`.
- Stock `OpenROAD.GlobalPlacement` with routability-driven RUDY placement
  (`PL_ROUTABILITY_DRIVEN=true`); `GRT_LAYER_ADJUSTMENTS = [0, 0.1, 0.1, 0, 0]`,
  `GRT_ADJUSTMENT=0`, `GRT_OVERFLOW_ITERS=100`, `RT_MAX_LAYER=Metal4`.
- `Project.PostGRTRepair` (`src/repair_design_postgrt_opts.tcl`) performs
  margin resize, low-slew buffers, and generic STA-driven hold insertion,
  including the macro `B_WEN` hold delay protected before routing.
- `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER = true` retained; shared store was
  not used (proposal only).

## Global routing / detailed routing / antenna evidence

- **Step 36 GRT (Metal4):** total congestion **0 / 0 / 0**; resource 719,319,
  demand 330,587 (45.96 %), wirelength **3,108,434 µm**; by layer:
  Metal2 120,180 / 220,913, Metal3 190,832 / 298,890, Metal4 19,575 / 199,516.
- **Main DRT:** reached 0 DRC on the general routing path except for 3 localized
  right-edge residual violations; the post-DRT antenna-repair reroute (116
  diodes inserted in iteration 1) re-routed the design and closed TritonRoute
  DRC to **0** (`drc` report empty).
- **Post-DRT antenna repair:** check started at **107 net / 110 pin**;
  iteration 1 inserted 116 diodes and closed main DRT to 0 violations
  (remaining antenna **9**); iteration 2 inserted 10 more diodes (remaining
  antenna **2**); iteration 3 inserted 2 more diodes and ended at **0 net /
  0 pin** violations.  Final antenna report:
  `runs/sram_vD/antfix/final_antennas.rpt` is empty and
  `route__antenna_violation__count = 0`.
- **LVS / DRC / XOR:** KLayout DRC 0, KLayout XOR 0, Netgen LVS clear
  (`design__lvs_error__count = 0`, all difference/unmatched counts 0), all
  after fill/RCX/STA/streamout.

## Resume flow and downstream checks

After the Metal4 routed + antenna-clean ODB was installed as the pre-fill
state, LibreLane was resumed with `--from Odb.RemoveRoutingObstructions` on
the `sram_vD` run directory.  The resumed flow completed **RC=0** with:
step 42 `Odb.RemoveRoutingObstructions`; `OpenROAD.CheckAntennas-1` 0/0;
`Checker.TrDRC` clear; disconnected-pins checker clear (0 critical); wirelength
report; `OpenROAD.FillInsertion`; `OpenROAD.RCX`; three-corner
`OpenROAD.STAPostPNR` (setup/hold/slew/cap clear); `Magic.StreamOut`;
`KLayout.StreamOut`; `KLayout.Render`; `Magic.WriteLEF`;
`KLayout.XOR`/Checker clear; `KLayout.DRC`/Checker clear; Magic SPICE
extraction; `Netgen.LVS`/Checker clear; all four timing checkers clean;
`Misc.ReportManufacturability` reports **Antenna Passed, LVS Passed, DRC
Passed**.  Flow log: `/home/twj/tmp/sram_vD_resume_downstream.log`; flow
directory: `/home/twj/asic/protoemu_g39/runs/sram_vD/`.

## Gate-level verification

Zero-delay functional gate-level simulation of the final Metal4 netlist
(`feac97189ec959bf68722594107185543d9444f76e61a1f15880bddcf471a295`) passes
**58/58** chip-top tests on Icarus (see `docs/GLS_G39.md`).

## Tiny Tapeout precheck

Official local Tiny Tapeout precheck (`tt-support-tools/precheck/precheck.py
--tech ihp-sg13cmos5l`) **PASSED (RC=0)** on the final Metal4 GDS:
all 10 checks ✅ in `reports/results.md` — KLayout pin label overlapping
drawing, KLayout SG13CMOS5L DRC, KLayout zero area, KLayout Checks, Pin
check, Boundary check, Layer check, Cell name check, Analog pin check,
Verilog syntax check.  Forbidden-layer/TopMetal1 checks found no shapes
(see `final/metrics_verification.txt` / precheck report in the WSL
workspace).  The final repo GDS contains no forbidden TopMetal1 layers
`(125,0)`/`(126,0)`.

## Notes for future reproductions

- In LibreLane, `--from Odb.RemoveRoutingObstructions` on an existing run
  directory reuses the last saved flow state as its input; the routed ODB must
  be installed at the ODB path recorded by that last state.
- The full hardening flow log is `/home/twj/tmp/sram_vD_full.log`; the
  post-DRT antenna repair log is `/home/twj/tmp/sram_vD_antfix.log`; the
  downstream resume log is `/home/twj/tmp/sram_vD_resume_downstream.log`.
- Historical TopMetal1 `sram_vC` records remain in `docs/GLS_VC.md`,
  `docs/STA_VC.md` and `docs/SDF_VC.md` for history; they are superseded by
  this Metal4 run.
