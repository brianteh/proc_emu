# DRT convergence — what the remaining violations are, and the change list

> 2026-12-14. Written while `runs/sram_g8` is still routing, so nothing here has
> been acted on yet. The point is to stop guessing: the run has plateaued with a
> stable *composition* of violations, and that composition names the layer and
> the geometry responsible.
>
> Related: `docs/SRAM_VARIANT.md` (the harden record), `src/pdn_cfg.tcl`,
> `odb_stripes.py`, `src/config.json`.

## 1. Where the run stands

Resumed 21:31 on 12-13 from `OpenROAD.DetailedRouting`, detached podman
container `sram_g8`, no watchdog gate. `DRT_OPT_ITERS = 64`,
`DRT_SAVE_DRC_REPORT_ITERS = 1`.

| iteration | violations |
|---|---|
| 0 | 16,197 |
| 3 | 4,121 |
| 15 | 2,926 |
| 23 | 2,466 |
| 32 | 2,283 |
| 40 | 2,357 |
| 41 | 3,642 (the 8-iteration rip-up) |
| 42 | 2,565 |

The trough falls 460, then 183, then **rises 74**. That is a plateau with a
periodic rip-up on top of it, not convergence: extrapolated to iteration 64 it
lands around 2,200–2,600, `47-checker-trdrc` fails, and no GDS is written.

More iterations are therefore not the fix, and this document is the argument for
what is.

## 2. What is left, measured

Iteration 40 (2,357 markers):

| type | count |
|---|---|
| Short | 1,777 |
| Metal Spacing | 580 |

| layer | count |
|---|---|
| **Metal4** | **2,314 (98.2 %)** |
| Metal3 | 27 |
| Metal2 | 16 |

Two shape facts matter more than the counts:

- **43.7 %** of marker centres lie inside a macro footprint.
- **698** of the Metal4 markers span more than 10 µm in Y — slivers running the
  full height of a macro, not local tangle.

A representative marker, verbatim from `drt-run-0/tt_um_protoemu.drc-40.rpt`:

```
violation type: Short
	srcs: net:_11581_ net:VPWR
	bbox = (48.3800, 115.1000) - (48.4050, 185.7400) on Layer Metal4
```

0.025 µm wide, 70.64 µm tall. Check it against the PDN: there is a VPWR stripe
centred at x = 46.20, 4.42 µm wide, so its right edge is 48.41. The signal wire
starts at 48.38 — **0.03 µm inside the power metal** — and it is on Metal4 track
48.48, which is 0.07 µm from that edge.

That is the whole failure class: signal wires placed on legal M4 tracks that are
a hundredth of a micron too close to power metal whose edges are not on those
tracks. There is no amount of rip-up that moves a track.

## 3. The four structures that share Metal4

| structure | geometry | source |
|---|---|---|
| Metal4 signal tracks | origin 0.48 µm, **pitch 0.48 µm**, vertical | `TRACKS X 480 DO 3591 STEP 480 LAYER Metal4` |
| standard-cell PDN | single-layer vertical, `PDN_VPITCH=50`, `PDN_VWIDTH=2.1` | `src/pdn_cfg.tcl`, `PDN_MULTILAYER=False` |
| extended stripes over the SRAM band | **4.42 µm wide, 8.84/17.68 µm pitch**, full core height: 56 stripes across x 20–723 | `odb_stripes.py` (`allocate_sram`), step `Project.ExtendPowerStripes` |
| the SRAM's own M4 power columns | `VSS!`/`VDD!`/`VDDARRAY!` pins, 4.42 µm wide, 8.84 µm pitch; LEF `OBS` on Metal4 covers only **52 %** of the footprint | `RM_IHPSG13_2P_64x32_c2.lef` |

And there is no escape layer: `RT_MAX_LAYER = Metal4`. TopMetal1 carries 0 µm of
signal and 0 vias — it is not a routing layer in this flow.

So over the macro x-band (41 % of the die width) roughly **half of the top signal
layer is power metal**, and the channels between the three macros (15.37 µm tall)
must fit their vertical signal wires into 4.42 µm gutters whose edges land
between tracks.

## 4. The change list

Ordered by cost. Each is an experiment with a stated prediction; none is
"increase an iteration count".

| id | change | file / knob | re-run from | cost |
|---|---|---|---|---|
| **D4** | bias GRT away from Metal4 | `GRT_LAYER_ADJUSTMENTS` | `OpenROAD.GlobalRouting` | minutes to edit, 2–4 h to a verdict |
| **D3** | keep a halo at macro edges | `GRT_MACRO_EXTENSION = 2–4` | `OpenROAD.GlobalRouting` | same |
| **D2** | block Metal4 over the macro footprints | `ROUTING_OBSTRUCTIONS`, or a local LEF with a full-bbox M4 `OBS` | `Odb.AddRoutingObstructions` / floorplan | 2–4 h |
| **D1** | narrow the extended stripes to 2.1 µm | `odb_stripes.py` stripe width, new option | `OpenROAD.GeneratePDN` | 4–6 h + an IR check |
| **D5** | make TopMetal1 a routing layer | `RT_MAX_LAYER = TopMetal1` | `OpenROAD.GlobalRouting` | 4–6 h, DRC-deck risk |
| **D6** | accept this routed DEF as evidence and re-harden later | — | — | 0 |

### D4 — bias the global router off Metal4 (do this first)

`GRT_LAYER_ADJUSTMENTS` already exists and is `[0, 0, 0, 0, 0]`. Raising the
Metal4 factor (e.g. `[0, 0, 0, 1.5, 0]`) makes the global router prefer M3 and
detours over the layer the power grid owns.

Why first: it is a config-only change, it re-runs nothing before GRT, and it is
a direct test of the diagnosis. If M4 markers are congestion-driven, the count
falls by more than half and the residual shifts to Metal2/Metal3 spacing. If the
count does not move at all, the markers are a shape-overlap problem in the grid
model rather than a demand problem, and D2 becomes the primary fix.

Risk: more M3 usage on a layer already carrying 1.39 mm, so watch GRT overflow %
(it was 64.16 % on this layout before) as well as the DRC count.

### D3 — a halo at the macro edges

`GRT_MACRO_EXTENSION = 0` today. Setting 2–4 µm keeps GRT from routing flush
against a macro, which is where the pin-face collisions cluster. Cheap, additive,
combinable with D4 in one run.

### D2 — stop routing over the macros at all

43.7 % of markers are inside a macro footprint, on a layer where the LEF declares
only the straps as obstruction. Two ways to close it:

1. `ROUTING_OBSTRUCTIONS` (the `Odb.AddRoutingObstructions` step) with one
   `(layer, llx, lly, urx, ury)` per macro — note `PDN_OBSTRUCTIONS` is **not**
   this knob: `Odb.RemovePDNObstructions` deletes those again right after PDN.
2. A project-local copy of the macro LEF whose Metal4 `OBS` is the full
   `0,0 – 702.83,74.87` rectangle, pointed at from `MACROS` in
   `src/config.json`.

Either way the macro interior stops being available to the router. The gutters
are only 48 % of the footprint, so the traffic has to go into the channels and
onto M3 — where D4's philosophy (use M3, not M4) already points.

### D1 — narrower stripes over the macro band

`odb_stripes.py` redraws the tile grid's stripes at the SRAM column width
(4.42 µm) across the whole macro band, which is what buys 50 % power coverage
there. A `--stripe-width` option set to the tile grid's 2.1 µm would double the
gutters to 6.74 µm and halve the power metal.

This is the one change that costs current: the wide stripes exist to carry the
array column current down to every macro. Do not ship it without an IR/PDN
check — `27-checker-powergridviolations` and the `PDN_CHECK_NODES` path are the
existing gates.

### D5 — TopMetal1 as a second routing layer

The structural fix: a real layer above the power grid instead of sharing Metal4
with it. `RT_MAX_LAYER` is `Metal4` because the ttihp configuration puts it
there, and TopMetal1's minimum width/spacing (1.6 µm class) makes it a bus layer
rather than a fine-pitch one. It also has to survive the DRC deck and the
tapeout rules.

Worth costing, not worth assuming: it changes what the design is routed on, not
just how well.

## 5. What would confirm or refute the diagnosis

| observation after D4+D3 | reading |
|---|---|
| M4 markers drop by >50 %, total < 800, residual on M2/M3 | diagnosis confirmed: it is a top-layer/power collision; continue with D2 |
| total unchanged, M4 unchanged | the markers are a grid-model/overlap artefact, not demand; go straight to D2 and, if that fails, D5 |
| total falls but GRT overflow rises past ~70 % | the design is out of top-layer resource and D5 is the only real answer |

Keep `DRT_SAVE_DRC_REPORT_ITERS = 1` for all of it: the per-iteration reports are
how this document was written, and `tools/drt_counts.py` turns them into the
trend line.

## 6. Cost and bookkeeping

- D3/D4 need a GRT+DRT re-run only: ~2–4 h to a verdict on this core.
- A PDN change (D1) or a layer change (D5) invalidates draft guides and must
  restart from `OpenROAD.GeneratePDN` — 4–6 h, and remember that a
  netlist-changing step invalidates guides entirely (resume from GRT, not DRT).
- None of this touches the netlist. The routed image, whenever it closes, still
  does not contain `MATCH`; that arrives only with a harden from synthesis. So
  the routing experiments and the RTL batch (`docs/PRIMITIVES.md`,
  `docs/EDGE_CAPTURE.md`) should be scheduled together, not one after the other.
- What not to do: raise `DRT_OPT_ITERS` and hope. Forty iterations of evidence
  say the floor stopped falling at 32 and rose at 40.
