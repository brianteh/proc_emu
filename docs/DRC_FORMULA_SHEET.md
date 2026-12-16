# DRC & Signoff Formula Sheet

> **Status:** current reference (distilled from the `sram_g12`–`sram_g38`
> hardening runs, 2026-12-16). Measured numbers in brackets are calibration
> points; current configuration/signoff summary: `docs/SRAM_VARIANT.md` and
> `docs/DRT_CONVERGENCE.md` §18.28.

Practical rules distilled from hardening the 3-engine SRAM Tiny Tapeout variant
(IHP `sg13cmos5l`, 8 x 4 tile, 60 MHz) from `sram_g12` through the final
signoff-clean `sram_g38` run. The numbers in brackets are the measured results
from `docs/DRT_CONVERGENCE.md` and `src/config.json`; use them as calibration
points, not as blind defaults.

**First rule:** a flow exit code is not signoff. Signoff is the conjunction of
the final checks on the final artifacts, with each count read from the final
check/metrics output.

```text
PASS =
    TrDRC                        == 0
AND CheckAntennas nets           == 0
AND CheckAntennas pins           == 0
AND KLayout_XOR differences      == 0
AND KLayout_DRC errors           == 0
AND LVS unmatched device/net/pin == 0 / 0 / 0
AND setup violations             == 0 in slow, typ, fast
AND hold violations              == 0 in slow, typ, fast
AND max-slew violations          == 0 in slow, typ, fast
AND max-cap violations           == 0 in slow, typ, fast
AND gate-level regression fails  == 0
```

Check the counts, not just the pass/fail field. For example, an intermediate
"DRC report" can be capped at 10,000 records per violation type; `DRT-0199`
in the router log is the authoritative total above that size.

## 1. Floorplan and placement formulas

### Density and inflation

```text
stdcell_density = placed_stdcell_area / free_row_area
min_feasible_density ~= original_placeable_area / free_row_area
GPL_inflation = (placed_area - original_area) / original_area
```

Keep enough free row area that placement is not forced into a high-inflation
solution. On this design, the difference between a good and bad floorplan was
large:

| Layout | Free row area | Min density / occupancy | GRT outcome | Verdict |
|---|---:|---|---|---|
| halo 0 / 0, old area | 1,040,713 um2 | 0.57 | overflow 2,695; 228 macro-crossing nets | reject |
| halo 5 / 10, old area | ~1.02 M um2 | - | overflow 1,149; 106 crossing nets | reject |
| halo 10 / 10, old area | 989,428 um2 | 0.60 min; 72.7 % placed | overflow 4; 0 crossing nets | accepted for g14/g16 |
| halo 43 / 10, after area/uncertainty cuts | 890,994 um2 | 56.8 % post-CTS density | overlap/congestion 0/0/0; 0 deep boxes | accepted for g26+ |

Rules:

1. **Do not press cells against SRAM faces.** Halo 0 recovered area but let
   cells crowd the narrow macro faces and brought 228 macro-crossing guide
   nets back.
2. **Halo is only worth enlarging after the netlist and timing-margin work.**
   Halo 43/10 was viable once the post-g16 audit and hold-uncertainty change
   shrank the standard-cell area.
3. **Prefer the 2 + 1 floorplan with every macro pin face looking into open
   cell area.** The three SRAM macros are fixed area; routing headroom is
   created by the corridors and pin faces, not by moving the arrays.
4. **Keep `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER: true`** (shared-store floorplan
   changes remain proposals). Do not trade away power-grid stripes to buy
   signal routing: the macro M4 pins occupy about half of that layer anyway.

### Track clearance and obstructions

- `EXTEND_STRIPES_TRACK_CLEARANCE: 0.48` withdrew ~11 % of M4 resource and
  caused 813 of 1,816 M4 guide boxes to overlap the new strip obstructions in
  g13. Combined with a dense floorplan, DRT jumped to 122,535 initial
  violations. **Do not combine a new obstruction experiment with a dense
  floorplan.**
- `ROUTING_OBSTRUCTIONS: null` is the baseline. Cross-check GRT usage before
  blaming the router for a congestion number.

### Placement preservation (targeted ECO rule)

```text
displacement = distance(new_location(cell), old_location(cell))
                 for every common cell name between two DEF/ODB snapshots
```

A small netlist edit made before global placement can move the entire layout:
in g35, 48 synthesis-inserted hold cells shifted numbering and gave a median
common-cell displacement of 37.7 um (some cells moved 1.6 mm). DRT was still
at 1,715 violations at pass 17, versus 92 at the same point in g34.

Move targeted fixes after placement instead:

- g36 inserted the same 48 hold cells in `Project.PostGRTRepair`; common-cell
  displacement was **median 0.0 um, max 15.24 um**, and DRT reached 0 at pass
  14.
- Check displacement after any post-GRT change if a DRT regression appears.
  Small max displacement is the evidence that the original congestion map was
  preserved.

## 2. Global routing (GRT) formulas and knobs

### Capacity accounting

GRT reports a resource for each layer. With a per-layer adjustment `a`:

```text
reported_resource(layer) ~= raw_resource(layer) * (1 - a)
overflow(congestion)      = sum over GCells of max(0, demand - capacity)
```

A positive adjustment removes capacity; it does not add wires. Lowering a
uniform adjustment therefore reduces overflow and lets GRT find legal paths.

### Fixed rules for this design

```text
RT_MAX_LAYER              = TopMetal1
GRT_ADJUSTMENT            = 0.0
GRT_OVERFLOW_ITERS        = 100
GRT_LAYER_ADJUSTMENTS     = [0, 0.1, 0.1, 0, 0]   # Metal1, M2, M3, M4, TM1
GRT_MACRO_EXTENSION       = 0
```

- The 5-entry adjustment array is in tech layer order: **Metal1, Metal2,
  Metal3, Metal4, TopMetal1**. The chosen vector derates only M2 and M3 by
  10 %.
- Why not a uniform `GRT_ADJUSTMENT` of 0.3? On g12, adjustment 0.3 produced
  2,836 overflow, 308 deep guide boxes in macros across 59 nets; 0.1 gave
  690 overflow and 20/8 boxes; 0.0 gave 28 overflow and 2/2 boxes; 0.0 with
  100 overflow iterations gave 18 overflow and 1/1 box. Guides are
  guide-confined in TritonRoute, so a guide crossing a near-100 %-covered
  macro footprint is an unfixable DRT floor.
- `GRT_MACRO_EXTENSION: 1` made the g12 probe worse (691 overflow, 31/13
  boxes); it was not used.

### Why TopMetal1 plus a targeted derate works

Probe on the post-CTS database with `RT_MAX_LAYER=TopMetal1` and
`GRT_ADJUSTMENT=0.0`:

| M2/M3 derate | M2 demand | M3 demand | M4 demand | TopMetal1 demand | Congestion | Macro crossing |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 121,504 | 196,886 | 12,029 | 9,708 | 0 | 1 box |
| 0.10 | 112,927 | 185,845 | 22,992 | 20,935 | **0** | **1 box** |
| 0.15 | 112,281 | 186,660 | 26,650 | 23,304 | 1 | 1 box |
| 0.20 | 111,367 | 180,641 | 32,179 | 28,482 | 125 | 11 nets |

The rule is: choose the largest derate that still has **0 congestion and 0
deep macro-crossing boxes**. Here that is 0.10. The targeted derate spills
about 20k track demand from the congested M2/M3 cell area onto M4/TopMetal1
without creating macro overflow.

TopMetal1 itself was worth using even before the derate: GRT probe with
TopMetal1 moved M2 demand 125,757 -> 121,504, M3 206,828 -> 196,886, cut GRT
wirelength 3.198 M um -> 3.151 M um, and reduced probe runtime from 28 s to
6 s. Final g32 GRT after all changes: total demand/resource 327,691/783,531
(41.82 %), M2 49.58 %, M3 61.02 %, M4 9.08 %, TopMetal1 27.08 %,
congestion **0/0/0**.

### Configuration-precedence trap

`tt_tool.py --create-user-config` can regenerate `user_config.json` from the
tech default and give it precedence over `src/config.json`. In g30 that
silently put `RT_MAX_LAYER` back to Metal4. **Always grep the resolved
`resolved.json` / `_env.tcl`** before launching, not only the source config.

### Guide-crossing acceptance test

Before letting DRT run, count guide boxes that lie inside a macro footprint.

```text
acceptable  <=>  deep_macro_guide_boxes == 0
                 (and no guide crosses a macro to connect a net)
```

A handful of edge false positives can be tolerated, but a guide box deep
inside a macro is a DRT floor. Fix floorplan/GRT capacity instead of spending
64 DRT passes on it.

## 3. Detailed routing (DRT) convergence

### Pass-count rules

1. **Do not judge a DRT floor before pass 3**, and route main DRT all the way
   to zero. Early passes can collapse sharply; later plateaus can break late.
   Examples:
   - g37 floor: 53,093 -> 23,431 -> 21,555 -> 9,900 -> ... -> 70 -> 70 -> 70
     -> 0 (pass 16).
   - g38: 53,843 -> 24,145 -> 21,953 -> 9,569 -> 5,175 -> 3,474 -> 2,707 ->
     1,991 -> 1,509 -> 935 -> 148 -> 48 -> 32 -> 32 -> 1 -> 1 -> 0 (pass 16).
2. **Use the router log total for large violation counts.** The DRC report
   writer caps each violation type at 10,000. The g14 report had 20,014
   records while the router log said 81,422. Read `DRT-0199 Number of
   violations`, not only the report files.
3. **Keep `-min_access_points 1 -clean_patches`** in this flow. A/B g26 vs
   stock defaults g27: pass 1 33,209 vs 48,186; pass 2 30,114 vs 44,808; pass
   3 at 40 % 22,731 vs 36,715. Do not mix in a Metal1-bottom via access
   option: the g23 probe aborted with `DRT-0073 No access point`.

### DRT troubleshooting order

```text
if DRT violations are huge (>50k):
    check deep macro guide boxes first; fix GRT/floorplan
elif DRT initial is reasonable but pass 1..3 stays high:
    check M2/M3 demand vs cell density; consider targeted GRT derate + TM1
elif DRT reaches a plateau:
    let it run through the plateau; check antenna/eCO changes did not perturb placement
elif DRT reaches 0 but signoff fails:
    check antenna, XOR/DRC, LVS, then routed-SPEF STA in that order
```

## 4. Antenna rule

### Cumulative area ratio (CAR)

For each antenna rule and net:

```text
CAR = antenna_conductive_area / connected_gate_or_diffusion_area
antenna_pass  <=>  CAR <= rule_limit
```

Examples from the g33 residual: limit 200, measured CAR 230.63/438.84 and
222.72. A diode insertion adds a safe discharge path and is checked by
`repair_antennas`.

### Repair-loop sizing

```text
loop:
    check_antennas
    if 0 nets and 0 pins: done
    repair_antennas      # inserts one diode per violating gate/net/pin pass
    detailed_route       # must return to DRC 0
```

- Do not stop at the pre-repair count. g32 had 91 net / 98 pin violations
  with repair disabled; g33, with only 3 iterations, ended at 2/2 residual
  violations; g38 needed **4 iterations and 156 antenna diodes** before final
  `CheckAntennas` = 0 nets / 0 pins.
- Set `DRT_ANTENNA_REPAIR_ITERS` with headroom (10 here), but verify final
  `check_antennas` = 0 rather than relying on the loop count.
- Any placement/cell edit (hold cells, low-slew buffers) can change the
  antenna set. Re-run the final antenna check after the final ECO.
- If the VM/container dies mid-iteration, recover from the last completed
  `drt-run-N/tt_um_protoemu.odb` that already has DRC 0, re-run
  `check_antennas -> repair_antennas -> detailed_route`, confirm 0/0, and
  resume the remaining flow. Do not assume the crashed iteration finished.

## 5. Setup, hold, slew and cap

### Timing inequalities

For a launch/capture path in one PVT corner:

```text
setup_slack = (T_clk + t_capture_clock - t_launch_clock)
              - (t_cq_max + t_logic_max + t_setup)

hold_slack  = (t_cq_min + t_logic_min)
              - (t_launch_clock + t_capture_clock + t_hold + t_uncertainty)
```

Pass means **minimum slack >= 0 in every corner and every endpoint** and zero
setup/hold violating endpoints. Final g38 numbers:

| Check | Slow (1.08 V, 125 C) | Typ (1.20 V, 25 C) | Fast (1.32 V, -40 C) |
|---|---:|---:|---:|
| Setup WNS (ns) | +2.7034 | +6.6164 | +8.9377 |
| Hold WNS (ns) | +0.1592 | +0.1248 | +0.0378 |
| Setup violations | 0 | 0 | 0 |
| Hold violations | 0 | 0 | 0 |
| Max-slew violations | 0 | 0 | 0 |
| Max-cap violations | 0 | 0 | 0 |

### Hold on SRAM macros: root cause and fix budget

The SRAM library hold constraint is large: **0.48-0.58 ns** on data, address
and control pins. With `CLOCK_UNCERTAINTY_CONSTRAINT = 0.25 ns`, every macro
input hold path needed roughly 14 `sg13cmos5l_dlygate4sd3_1` delay cells.
Measured flow test:

| Hold settings | Hold endpoints | Hold buffers | Post-CTS stdcell area |
|---|---:|---:|---:|
| uncertainty 0.25, margins 0 | 2,174 | 2,297 | 539,530 um2 |
| uncertainty 0.10, margins 0 | **140** | **243** | **505,989 um2** |

That change alone saved 33,541 um2 (6.2 %) / 2,054 cells with setup clean.
Rules:

1. **Do not hide real uncertainty by zeroing it without signoff evidence.**
   Reduce an over-conservative margin only when the final STA still repairs
   every endpoint in all corners.
2. **Use targeted per-endpoint delay cells, not a global hold margin, for
   near-zero residuals.** On g34 a global `repair_timing -hold` probe needed
   4 buffers at margin 0.0, 8 at 0.02 ns, 26 at 0.05 ns, 107 at 0.08 ns and
   567 at 0.10 ns. The targeted fix put two `dlygate4sd3_1` cells on each of
   the 24 worst flop endpoints: **48 tiny cells** (16.33 um2 each).
3. **Insert hold cells after placement.** The g35 synthesis-inserted cells
   perturbed global placement (median common-cell displacement 37.7 um); g36
   post-GRT insertion preserved placement (median 0.0 um) and converged.
4. **Count delay cells from the endpoint slack, then verify.**
   `n_extra ~= ceil((target_slack - measured_slack) / delay_per_cell)`, with
   signoff margin; do not assume the nominal cell delay. In this design the
   total post-GRT hold cells grew to 116: original 24 x 2 = 48, plus 30 flop
   + 1 macro path = 31, plus 31 flop + 6 macro pins = 37 (48 + 31 + 37 =
   116). Six of the macro cells go before the `A` input of the direct
   `buf_4` at the macro pin, preserving the pin buffer.
5. **Expect post-route perturbation.** The same macro `B_DIN[1]` hold path was
   +0.037/+0.047/+0.046 ns in g34 but -0.0076/-0.0172/-0.0479 ns after g36's
   48 hold cells plus DPL legalization. Leave margin beyond the expected
   legalization/routing shift (the final g38 fast WNS is +0.0378 ns with a
   specific 7-cut hold hardening pass, not an accident).

### Slew and max-cap rules (use routed SPEF)

GRT estimates are not timing proof. On g32, GRT underestimated some net caps
by about 2.2x (0.17 vs 0.375 pF), and pre-DRT setup saw +7.17 ns while routed
SPEF STA saw +3.16 ns typ and **-2.81 ns slow**. Routed slews can also be up
to about 2.4x the GRT estimate. **Find residual max-slew/max-cap nets from the
post-route SPEF report**, not from GRT alone.

Useful limits from this library/design:

```text
logic max-slew limit        ~= 2.5074 ns
macro input max-slew limit  ~= 0.5952 ns
macro DOUT max-cap limit    ~= 0.064 pF   (routed loads 0.07-0.104 pF failed)
```

Fix hierarchy that worked:

1. First eliminate weak minimum-size drivers: replace all `buf_1 -> buf_2`
   and `inv_1 -> inv_2`. Measured SPEF probe: setup WNS -2.81 -> +3.74 ns,
   max-slew pins 117 -> 31, max-cap pins 72 -> 21 (about +23k um2).
2. Buffer long macro input/output nets. For a macro DOUT net, a 3-stage
   `buf_4` series chain places the first hop near 1/4 of the macro-to-load
   distance, keeping the 64 fF macro pin net under limit. Add a `buf_4` on all
   192 A_DIN/B_DIN bit nets, and put the first buffer directly on the row
   outside the macro pin face rather than letting it sit hundreds of um
   sideways.
3. Use a post-GRT low-slew scan: slow-corner nets above 40 % of their
   max-slew limit (or with GRT max-cap violations) insert one `buf_4` next to
   the driver; `GRT_DESIGN_REPAIR_MAX_SLEW_PCT/CAP_PCT = 60`. g38 had 40
   low-slew buffers = 36 base candidates + 4 forced near-limit nets.
4. If one net remains, upsize only that driver. g37's only slew violation was
   `_39710_/B1`, limit 2.507400 ns, slew 2.529546 ns. Swapping the net driver
   `_75420_` from `buf_2` to `buf_4` reduced the passed pin slew to
   1.914383 ns (buf_8 would give 1.651 ns but was unnecessary); hold was
   unchanged. The other near-limit nets forced into the scan were `b_din[7]`
   (2.206 ns), `_28134_` (2.097), `b_din[6]` (2.023) and `raw[14]` (2.014).
5. **Verify all three corners after any ECO.** A master swap that fixes slow
   slew must not create a hold or cap failure elsewhere.

## 6. LVS, port-net rename and netlist hygiene

When a post-GRT low-slew buffer is inserted on a top-level output port, the
port BTerm moves to the new buffer output net. If the old driver net keeps the
port name, the Verilog writer can emit:

```text
assign uio_out[3] = proj_pg_net_20;
```

The source netlist then shorts the old driver and the buffer output, while the
layout has two separate nets -> Netgen reports one unmatched net:

```text
LVS: unmatched nets = 1 (uio_out[3]); device counts still match
```

Correct rename procedure:

```text
old_driver_net = net originally driven by the output port driver
new_buffer_net = buffer output net
move BTerm(s) from old_driver_net to new_buffer_net
rename old_driver_net to <port>__pg_drv
rename new_buffer_net to <port>
verify: 0 assign statements, old driver -> <port>__pg_drv,
        buffer output -> <port>
```

This fixed g34's LVS failure in g35; g38 LVS is clear with 0 unmatched
devices/nets/pins and `lvs_error = 0`.

## 7. DRC, XOR, LVS and signoff checks

### KLayout DRC is the DRC verdict

- **KLayout SG13CMOS5L full runset** is the signoff DRC (0 errors; the g32
  run took 715.5 s). Run it on the final GDS.
- **Magic DRC is not the signoff gate here and is disabled.** The 324 Magic
  illegal-overlap warnings are a stable baseline seen across g33, g34, g36,
  g37 and g38; do not confuse that baseline with a KLayout DRC failure.
- **KLayout XOR** compares the Magic and KLayout GDS streams; require
  0 differences before trusting either stream.
- **TrDRC** (`Checker.TrDRC`) must be clear at the same time; a clean
  KLayout DRC does not excuse a non-zero routed DRC count.
- **IRDrop report** is a report step, not a DRC check. The long-standing
  PSM-0069 VPWR connectivity baseline made the report fail on g32; the final
  flow sets `RUN_IRDROP_REPORT: false`. Do not use that workaround to conceal
  any other check.

### Final signoff snapshot (g38)

| Item | Final value |
|---|---|
| TritonRoute DRC errors | 0 |
| CheckAntennas nets / pins | 0 / 0 |
| KLayout XOR differences | 0 |
| KLayout DRC errors | 0 |
| Netgen LVS | clear; 0 unmatched device/net/pin; `lvs_error = 0` |
| Setup WNS slow/typ/fast | +2.7034 / +6.6164 / +8.9377 ns, 0 violations |
| Hold WNS slow/typ/fast | +0.1592 / +0.1248 / +0.0378 ns, 0 violations |
| Max slew / max cap | 0 violations in all corners |
| Final routed wirelength | 2,511,572 um |
| Antenna diodes | 156 |
| Final DEF components | 45,584 |

Final artifacts live under `runs/sram_g38/final/` (`gds/`, `klayout_gds/`,
`mag_gds/`, `lef/`, `def/`, `odb/`, plus SDF/SPEF/metrics).

## 8. Gate-level simulation and verification rules

### Scope separation

- **Zero-delay GLS is functional proof** that the hardened gate netlist
  implements the tested behavior. It is **not** STA/SDF timing proof; STA on
  routed SPEF is the timing proof. Post-layout SDF simulation is deliberately
  descoped (F48).
- Always snapshot and verify the netlist hash before a GLS run:
  `sha256sum runs/sram_g38/final/nl/tt_um_protoemu.nl.v`.
- The hardened netlist instantiates `RM_IHPSG13_2P_64x32_c2` three times. GLS
  therefore needs the PDK SRAM behavioral core as well as the macro wrapper:

```text
PDK/.../sg13cmos5l_stdcell/verilog/sg13cmos5l_udp.v
PDK/.../sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v
PDK/.../sg13cmos5l_io/verilog/sg13cmos5l_io.v
PDK/.../sg13cmos5l_sram/verilog/RM_IHPSG13_2P_core_behavioral_ideal.v
PDK/.../sg13cmos5l_sram/verilog/RM_IHPSG13_2P_64x32_c2.v
gate_level_netlist.v
```

Compile defines for the zero-delay functional run:

```text
-DGL_TEST -DFUNCTIONAL -DSYNTHESIS
```

- Suppress cell-level FST dumping under `GL_TEST`; dumping ~94k cells makes
  a single test slower than the useful simulation itself.
- The OSS-CAD-Suite `vvp` wrapper sets `PYTHONHOME` to the suite directory and
  breaks the venv cocotb Python initialization (`failed to get the Python
  codec of the filesystem encoding`). If `/usr/bin/iverilog` is absent and
  cocotb cannot initialize, invoke the suite's `libexec` binaries directly
  with `PYTHONHOME`/`PYTHONEXECUTABLE` unset (local shims under
  `/home/twj/tools/sim-bin/` do this). This is a toolchain workaround, not a
  test change.

### Test integrity rules

- **Never weaken tests or the golden model to make GLS pass.** If a
  gate-level-only failure appears, isolate whether the mismatch is an RTL bug,
  a netlist/ECO connectivity bug, a missing PDK model, or a testbench timing
  assumption; fix the real cause.
- Run a smoke test first (`test_top.test_top_id_and_registers`), then the full
  top suite. The top suite has 49 tests; record pass/fail count, simulated
  time, wall time and netlist SHA-256.
- A passing test is counted only if it is the intended final hardened netlist
  and all 49 tests run to completion with zero failures. Keep the zero-delay
  result separate from any SDF/timing claim. On `sram_g38` the full 49-test
  run completed in 1,156 s with `TESTS=49 PASS=49 FAIL=0 SKIP=0` and netlist
  SHA-256 `8bb18bc287bf6d217605baaaf2595dfcc20cbc95425b8056a926bf6cfaabee9e`
  (`docs/GLS_G38.md`).

## 9. One-page triage table

| Symptom | First check | Formula / knob | Evidence from this design |
|---|---|---|---|
| DRT initial route > 50k, M2/M3 short storm | Deep macro guide boxes; cell density | GRT 0.0 / 100 iters; TopMetal1; targeted M2/M3 0.1 derate; halo | g12 2,836 overflow at adj 0.3 -> 18 at 0.0/100; g32 zero congestion and 0 DRT after pass 19 |
| GRT congestion on M2/M3 | Layer demand vs resource | `GRT_LAYER_ADJUSTMENTS [0,0.1,0.1,0,0]`, `RT_MAX_LAYER TopMetal1` | M2/M3 demand drops ~20k; 0/0/0; 0.15 gives 1 congestion, 0.2 gives 125 |
| Guides crossing SRAM footprints | Macro halo/capacity | Raise halo or restore capacity; never accept deep crossing boxes | Halo 0: 228 crossing nets; halo 10/10: 0; GRT_MACRO_EXTENSION 1 made it worse (691 overflow) |
| DRT pass series plateaus | Whether floor < 3 or early stop | Run through pass 3; use `DRT-0199`, not capped report | g14 report capped at 10,000/type vs 81,422 log total; g38 broke 1 -> 1 -> 0 at pass 16 |
| Antenna still failing at end | Number of repair iterations; final `check_antennas` | Loop check -> repair -> DRT until 0; budget 10 iters; add diodes | g33 still 2/2 after 3 iters; g38 101 -> 19 -> 4 -> 2 -> 0 with 156 diodes |
| Hold violations after ECO | Routed hold WNS in all corners; placement shift | Targeted post-GRT delay cells; uncertainty change only with signoff evidence | 0.25 -> 0.10 uncertainty: 2,297 -> 243 buffers, -33,541 um2; 48 post-GRT cells preserved median 0.0 um displacement |
| Slow max-slew near limit | Routed SPEF slew at pin; GRT estimate | Buffer weak logic nets; upsize specific driver | g37 `_39710_/B1` 2.529546 -> 1.914383 ns by `buf_2 -> buf_4`; g38 0 slew violations |
| Max-cap on macro pins | Driver distance and buffer stages | Buffer at pin-face row; 3-stage buf_4 DOUT chain; buf_4 DIN | g33 first stage up to 370 um away; g34 placed 423-438 macro-side buffers on pin-face rows; 0 cap in g38 |
| LVS one unmatched net | `assign` short or port-net rename | Old net `<port>__pg_drv`, new buffer net `<port>`; 0 `assign` | g34 unmatched `uio_out[3]`; g35+ clean, g38 lvs 0/0/0 |
| KLayout DRC/XOR fails | Wrong stream or real geometry | Run KLayout full runset + XOR on final GDS; verify metric counts | g32/g34/g36/g37/g38 KLayout DRC 0, XOR 0; 324 Magic overlap warnings are baseline, Magic DRC disabled |
| GLS fails to compile or hangs | Missing SRAM model, FST dump, toolchain env | Include SRAM behavioral core; `-DGL_TEST -DFUNCTIONAL -DSYNTHESIS`; fix `PYTHONHOME` shim | g38 netlist compiles in 3.3 s; smoke test `test_top_id_and_registers` passes; full 49-test run must end 0 failures |

## 10. Final checklist before calling it done

1. Netlist SHA-256 recorded; GLS runs the final `sram_g38` netlist and full
   top suite has 0 failures.
2. `src/config.json` matches the final run and resolved config confirms
   `RT_MAX_LAYER = TopMetal1`, `GRT_LAYER_ADJUSTMENTS = [0,0.1,0.1,0,0]`,
   `GRT_ADJUSTMENT = 0.0`, `CLOCK_UNCERTAINTY_CONSTRAINT = 0.1`,
   `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER = true`.
3. Main DRT final report says 0; post-DRT antenna loop ended with
   `check_antennas` 0 nets / 0 pins.
4. KLayout XOR = 0 and KLayout DRC = 0 on the final GDS; LVS reports 0
   unmatched devices/nets/pins.
5. Routed-SPEF STA has zero setup, hold, max-slew and max-cap violations in
   slow, typ and fast corners.
6. Only the intentional baseline warnings remain (324 Magic illegal overlaps,
   Magic DRC not reported, long-wire report, antenna property note).
7. Commit only our files; never overwrite another session's work.
