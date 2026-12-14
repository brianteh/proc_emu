# Using the IHP SRAM in a compact tile: what makes DRT easy

> 2026-12-14. Written while the three-macro floorplan in `runs/sram_g8` plateaus
> at ~2.6 k detailed-routing violations. The macro's own geometry is measured
> from the PDK views; the guidance is cross-checked against a design that
> hardened the same tile, same PDK, same flow with two of these memories and
> reached **zero** DRT violations.
>
> Related: `docs/DRT_CONVERGENCE.md` (the measurements and the pass profile),
> `docs/VIEWING_LAYOUT.md` (how to look), `src/config.json`, `odb_stripes.py`.

## 1. The macro as the router sees it

`RM_IHPSG13_2P_64x32_c2`, measured from its LEF:

| | |
|---|---|
| size | **702.83 × 74.87 µm** (long and thin) |
| signal pins | **150, all on one long edge, all on Metal2**, 0.26 µm tall |
| pin pitch | irregular: 7.14 µm ×64, 2.55 ×32, 0.85 ×30, 1.02 ×8, **0.51 ×6** |
| pin centres vs the M2 track grid | off by median **0.13 µm**, worst **0.24 µm** — every pin needs a jog |
| Metal2 obstruction behind the face | **1,212 rects within 5 µm of the pin edge** |
| power pins | `VSS!`/`VDD!`/`VDDARRAY!` on **Metal4**, 4.42 µm wide, **8.84 µm pitch** → 50 % of the layer over the footprint |
| supply split | `VDD!` covers the lower 47.045 µm, `VDDARRAY!` the band above 53.41 µm, `VSS!` full height |
| LEF obstruction | Metal1 and Metal3 **fully**, Metal2 mostly, Metal4 **only 52 %** (the columns) |

Two consequences the rest of this document builds on:

- **Over the array the only usable layer is Metal4**, and only in the 4.42 µm
  gutters between supply columns. Any signal that crosses the macro is competing
  for ~9 tracks per 8.84 µm of width.
- **The pin face is the only way in or out**, and it is dense, off-grid, and
  backed by Metal2 obstruction. It needs a corridor in front of it, not a slot.

## 2. The reference design on the same tile

`kdp1965/ihp-um-janestreet-prism` puts two `1P_512x32` macros (416.64 × 191.34)
on the same 1724.16 × 710.64 tile, in the same LibreLane flow, and hardens with
**0 DRT violations, 0 KLayout DRC, clean LVS**.

| | reference | this design |
|---|---|---|
| macros | 2 × 416.64 × 191.34 (tall) | 3 × 702.83 × 74.87 (long and thin) |
| total macro area | 159,443 µm² | **157,863 µm² — the same** |
| arrangement | two at the left, **pin faces facing each other across 99.7 µm** | three stacked, **pin face 15.37 µm from the next macro** |
| routing obstructions over the macros | **Metal2–Metal4, whole footprint** (inset ~2.6 µm at the pin edge) | none |
| macro halo | 2 µm | 10 µm (100 % of a 15.37 µm channel) |
| PDN | grid numbers taken from the macro's column pitch, so stripes land on columns without nudging | stripes nudged onto columns by `odb_stripes.py` |
| Magic / KLayout DRC | Magic off with the illegal-overlap waiver, **KLayout DRC on** with the CMOS5L deck | both off (`RUN_KLAYOUT_DRC: 0`) |

Same silicon budget, opposite shape. The reference's own reason for obstructing
the footprint is the sentence to remember:

> the LEF already declares the inside as obstructed, but a TT CMOS5L tile routes
> on Metal2–Metal4 only, so there is no free layer above the macro and I want the
> router to have no ideas about crossing it.

Their measured cost of feeding **every** supply column (vs every other) is small
— wirelength +0.8 %, global-route overflow +1.9 %, DRT passes 21 → 28, IR
0.38 → 0.27 mV — which says the stripes are not what stops a design routing.
They stepped down to every-other only because a latch macro with Metal4 *signal*
pins sat above the SRAM.

## 3. Why this design's floorplan is the opposite of the guidance

Measured at pass 14–15 of `runs/sram_g8` (`docs/DRT_CONVERGENCE.md` §12–13):

| | |
|---|---|
| violations inside the three arrays | **1,856 (54 %)** — signals crossing the gutters |
| violations in the channel that carries a pin face | **1,113 (33 %)** |
| violations in the other 15.37 µm channel | 43 |
| violations right of the macro band (no macros) | **1** |
| cells that could use those channels | 0 — the 10 µm halos already keep them out |

Every macro is `FS`, which puts the pin edge at the **top** (95.03, 185.27,
275.51 µm), so two of the three faces discharge into 15.37 µm slots and the
arrays above them are crossed because the LEF leaves 48 % of Metal4 nominally
free. Both halves of the reference's advice are missing.

## 4. Post-mortem: why the layout of record is what it is

This is worth recording because the configuration looks arbitrary and is not: it
is four layers of sediment, and only one layer was a deliberate decision about
routing.

| setting | first appeared | why it is there |
|---|---|---|
| `RUN_KLAYOUT_DRC: 0`, `RUN_KLAYOUT_XOR: 0` | first commit, `3cb2729` (2026-12-12) | **ttihp template defaults**, set before any SRAM existed. Not an SRAM decision. |
| `RUN_MAGIC_DRC: 0`, `ERROR_ON_ILLEGAL_OVERLAPS: 0` | `16c5c57` (2026-12-13) | added together with the macro and the reference's PDN recipe |
| `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER: true` | `16c5c57` | copied from the reference project, where the stated reason was a *latch macro carrying Metal4 signal pins above the SRAM*. No such macro exists here, so the reason never transferred. |
| `ROUTING_OBSTRUCTIONS` | **never set in any commit** | the footprint obstruction was never tried in this repository |
| macro placement, 15.37 µm channels | `ba3d214` (2026-12-13) | chosen over three measured alternatives — see below |

### The decision, as it was taken

The spread layouts were not untried. `docs/SRAM_VARIANT.md` §"Harden progress"
records the four candidates, and `ba3d214` picked between them:

| run | layout | GRT usage | DRT pass 0 |
|---|---|---|---|
| `sram_pnr2` | **tight stack, 15.37 µm** | **64.16 %** | **4,417** |
| `sram_full` | stack, 0.49 µm | 55.83 % | 15,700 |
| `sram_full2` | 2 + 1 rows | 66.52 % | 57,203 (died at iter 0; 12,286 was mid-route) |
| `sram_fs` | `FS`, 85 µm channels | 67.92 % | 53,288 (killed at 70 %) |

The commit message states the rule that was applied: *"the spread layouts measured
worse at global route, which is what separates routes from non-routes on this
flow."* So the floorplan was chosen on **global-route usage percentage** and
**pass-0 DRC count**.

### Which of the two metrics misled, and how

1. **Pass 0 does not rank floorplans.** On the chosen layout, pass 1 is 15,338
   violations of which **14,530 are Metal2 and 8,227 are nowhere near a macro**
   (`docs/DRT_CONVERGENCE.md` §13). That initial-route storm is gone by pass 4
   and never returns. The metric used to reject the alternatives mostly measured
   the storm.
2. **Global-route usage is a gate, not an objective.** The reference's ≤ 67 %
   threshold was derived on a design whose pin faces had ~100 µm in front of
   them. On this design the tight stack scored best on that number *while*
   failing to detail-route — 64.16 % usage and a 2.3 k floor.
3. **The alternatives were never run to a floor.** The 85 µm run was killed at
   70 % of its first pass; the 2+1 run was a one-iteration probe. Nobody compared
   the trough, which is the only comparable number.
4. **The gate of the time hid plateaus.** `tools/drt_watchdog.sh` then required
   the count to halve by pass 10. A layout that plateaus at 2.3 k passes that
   comfortably; the floor only becomes visible around pass 32.

### The corrected rule

Rank floorplans on the **trough**, by class: `tools/drt_profile.py`, Metal4
inside a macro, same pass, after the first rip-up (pass ≥ 18). Use GRT usage as a
*hard gate* (if it is over ~70 % the design will not route at all) rather than as
the thing being optimised. And run every candidate far enough to show a floor —
one pass or a kill at 70 % is not a measurement.

The honest caveat: this does not prove the spread layouts would have worked.
What proves they are worth re-running is §2 — a design on this tile with the same
total macro area and 99.7 µm in front of every pin face reached zero.

## 5. What to change

| # | change | config | effect |
|---|---|---|---|
| 1 | **≥ 50 µm of cell-free corridor in front of every pin face** | macro locations (below) | the face is the corridor; 1,113 → expect near zero |
| 2 | **obstruct the footprint on Metal2–Metal4**, inset ~2.6 µm at the pin edge | `ROUTING_OBSTRUCTIONS` | the array-crossing class (1,856) cannot exist |
| 3 | halo ≈ half the chosen channel, so logic cannot terrace into the corridor | `FP_MACRO_VERTICAL_HALO` / `FP_MACRO_HORIZONTAL_HALO` | keeps 1 and 2 true after placement |
| 4 | orient faces at open cell area, not at another macro | `orientation`: `FS` = pins up, `N`/`R0` = pins down | every face gets ≥ 200 µm |
| 5 | run the KLayout deck, keep Magic off with the waiver | `RUN_KLAYOUT_DRC: 1`, `KLAYOUT_DRC_RUNSET`, `RUN_MAGIC_DRC: 0`, `ERROR_ON_ILLEGAL_OVERLAPS: 0` | a GDS that is actually checked; Magic flags the LEF's Metal4 bar between `VDD!` and `VDDARRAY!` on every full-height stripe, which is not metal in the GDS |
| 6 | antenna diode beside each SRAM input if the antenna report complains | dedicated step, as in the reference | the macro's Metal2 pins carry antenna numbers |
| 7 | keep tying both supplies: `VDD!` and `VDDARRAY!` to `VPWR`, `VSS!` to `VGND` | `PDN_MACRO_CONNECTIONS` (already done) | a floating array passes DRC and LVS and is a brick |

## 6. Two floorplans, ready to apply

Both are **untested** — they are the next experiment, not a result. Both need a
re-run from the floorplan step, and both should be judged with
`tools/drt_profile.py` on the Metal4-inside-macro series at the same pass.

### Option A — same stack, 85 µm channels (three numbers)

Minimal change; the PDN columns stay at the same x, so `odb_stripes.py` keeps
working unchanged.

```json
"instances": {
  "u_top.u_e0.u_store.u_macro": { "location": [20.16, 20.16],  "orientation": "FS" },
  "u_top.u_e1.u_store.u_macro": { "location": [20.16, 180.03], "orientation": "FS" },
  "u_top.u_e2.u_store.u_macro": { "location": [20.16, 339.90], "orientation": "FS" }
}
```

Band: 20.16 → 414.77 µm (3 × 74.87 + 2 × 85). Each face looks into 85 µm; the
top face into open area. Leaves 292 µm of core height below the band plus the
whole right side for logic — ~906 kµm² of cell area against 423 kµm² of cells.

### Option B — 2 + 1, every face into open area (recommended)

Two macros on the bottom row, the third above the left one, all faces up into
cell area rather than into each other.

```json
"instances": {
  "u_top.u_e0.u_store.u_macro": { "location": [20.16,  20.16], "orientation": "FS" },
  "u_top.u_e1.u_store.u_macro": { "location": [1000.0, 20.16], "orientation": "FS" },
  "u_top.u_e2.u_store.u_macro": { "location": [20.16,  300.00], "orientation": "FS" }
}
```

- macro 0 face (95.03) looks into 205 µm of cell area below macro 2;
- macro 1 face (95.03) looks into 612 µm of open area;
- macro 2 face (374.87) looks into 332 µm of open area;
- the two bottom macros are 277 µm apart in x, which also gives the band a second
  way through for signals leaving to the right.

Costs: the PDN must reach two x positions (the step allocates per instance, so
it does), and the left column carries two macros 205 µm apart.

Halo: use `FP_MACRO_VERTICAL_HALO: 43`, not 85. The halo is only a row-cut frame
(`cut_rows -halo_width_y`, `tapcell -halo_width_y`), not a routing blockage; in
this layout halo 85 cuts 36.2 % of row sites and forces placement to 63 %
density against the 55 % target, while halo 43 measures 491,068 sites /
890,994 µm² free (minimum feasible density 0.54) and still keeps a clear zone at
every pin face. The old `sram_full2` probe
(2026-12-13) also had a different geometry — e1 at x = 740.16 (17 µm gap) and e2
at y = 600 (face 36 µm from the die edge), halo 10 — and died at iteration 0
with 57,203 initial-route violations; it never got a pass-1 report.

### Obstructions for either option

`ROUTING_OBSTRUCTIONS` takes `layer llx lly urx ury` in µm. For each macro at
`(x, y)` with size 702.83 × 74.87 and pins on the **top** edge, stop 2.6 µm
short of that edge so the pins keep their escape:

```json
"ROUTING_OBSTRUCTIONS": [
  "Metal2 20.16 20.16 722.99 92.43",
  "Metal3 20.16 20.16 722.99 92.43",
  "Metal4 20.16 20.16 722.99 92.43"
]
```

(one triple per macro, `ury = y + 74.87 − 2.6`). If a macro is placed `N`, the
inset moves to the bottom edge instead.

## 7. Power, and the two traps in this macro family

- **The stripe must land on a column.** Our step nudges each drawn stripe onto
  the nearest macro column, which is why the PDN works today; the reference gets
  the same result by choosing grid numbers from the column pitch. Either way,
  check it in the viewer with Metal4 only: every stripe crossing the macro must
  sit centred on a coloured column, not in a gutter.
- **The Metal4 bar at y ≈ 47–53 µm (macro-local)** separates `VDD!` from
  `VDDARRAY!`. A full-height stripe crosses it, Magic calls that an illegal
  overlap, and there is no metal there in the GDS. That is why the reference
  runs `RUN_MAGIC_DRC: 0` with `ERROR_ON_ILLEGAL_OVERLAPS: 0` and puts its trust
  in the KLayout CMOS5L deck — which is currently **off** here.
- Supply choice: with nothing carrying Metal4 signal pins in the same x range,
  all columns may be fed (reference measured the routing cost above); we have no
  such macro, so our `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER: true` is buying
  nothing and could be revisited once the design routes.

## 8. How to judge the result

- `python3 tools/drt_profile.py runs/<tag>` — the series that matters is
  **Metal4 inside a macro** at the same pass, after the first rip-up (pass ≥ 18).
- `python3 tools/drt_map.py runs/<tag> --crop 0 0 760 320` — the map should go
  quiet inside the black macro rectangles; any dot inside one means an
  obstruction is missing or inset wrongly.
- A floorplan that works has the channel/array classes vanish and the residual
  move to ordinary cell-area spacing on Metal2/Metal3 — which is what a mature
  router can finish.

## 9. Sources

- Reference design and its SRAM walkthrough (same tile, same PDK, zero DRC):
  <https://kdp1965.github.io/ihp-um-janestreet-prism/ihp_sram_macro.html>
- The macro's own datasheet and LEF:
  `$PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_sram/{doc,lef}/RM_IHPSG13_2P_64x32_c2.*`
- Macro-placement guidance (channels wide enough or closed; clear space at pin
  faces; pins facing their logic): <https://www.ivlsi.com/macro-placement-in-vlsi/>
- OpenROAD on halos and channels around macros:
  <https://github.com/The-OpenROAD-Project/OpenROAD/discussions/3216>
- TritonRoute (search-and-repair cannot create tracks):
  <https://vlsicad.ucsd.edu/Publications/Journals/j133.pdf>
- LibreLane macro/PDN/detailed-routing variables:
  <https://librelane.readthedocs.io/en/latest/reference/step_config_vars.html>
