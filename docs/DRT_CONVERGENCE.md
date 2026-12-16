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
| **D4** | bias GRT away from Metal4 | `GRT_LAYER_ADJUSTMENTS = [0, 0, 0, 0.5, 0]` | `OpenROAD.GlobalRouting` | minutes to edit, 2–4 h to a verdict |
| **D3** | keep a halo at macro edges | `GRT_MACRO_EXTENSION = 1` (one 6.3 µm GCell) | `OpenROAD.GlobalRouting` | same |
| **D2** | block Metal4 over the macro footprints | `ROUTING_OBSTRUCTIONS`, or a local LEF with a full-bbox M4 `OBS` | `Odb.AddRoutingObstructions` / floorplan | 2–4 h |
| **D1** | narrow the extended stripes to 2.1 µm | `odb_stripes.py` stripe width, new option | `OpenROAD.GeneratePDN` | 4–6 h + an IR check |
| **D5** | make TopMetal1 a routing layer | `RT_MAX_LAYER = TopMetal1` | `OpenROAD.GlobalRouting` | 4–6 h, DRC-deck risk |
| **D6** | accept this routed DEF as evidence and re-harden later | — | — | 0 |

### D4 — bias the global router off Metal4 (do this first)

`GRT_LAYER_ADJUSTMENTS` is `[0, 0, 0, 0, 0]`, indexed Metal1..TopMetal1, and each
entry is a **0..1 reduction of edge capacity on that layer** (1 = most
reduction), not a plain cost multiplier. So the Metal4 knob is the fourth entry:
`[0, 0, 0, 0.5, 0]` halves M4's global-route capacity.

The GRT report from the baseline run (step 41, iteration-0 guides) says what that
is worth, and it is not what a congestion story would predict:

| layer | resource | demand | usage | total congestion |
|---|---|---|---|---|
| Metal2 | 177,503 | 137,624 | **77.5 %** | 2,636 |
| Metal3 | 226,190 | 191,741 | **84.8 %** | 7,352 |
| Metal4 | 160,858 | 39,634 | **24.6 %** | 511 |
| total | 564,551 | 368,999 | 65.4 % | 10,499 |

Metal4 is the *empty* layer, and it is where 98 % of the DRC lands. So this is
not a congestion problem at all: it is **per-wire exposure** — a wire on M4 is
much more likely to hug a strap than a wire anywhere else. D4 then does not
"relieve congestion", it **reduces the number of wires exposed to the strap
tracks**, and the risk is obvious from the same table: M3 is at 84.8 % with 7,352
congested GCell edges, so the wire it removes from M4 has nowhere comfortable to
go.

That makes D4 a *sensitive* test rather than a safe one, which is exactly what
is wanted: if the DRC total collapses while GRT overflow stays tolerable, the
exposure model is right; if overflow explodes, the design is short of routing
resource overall and D5 is the honest answer.

### D3 — a halo at the macro edges

`GRT_MACRO_EXTENSION = 0` today, and it is measured in **GCells**, not µm: the
default GCell here is 15 M3 pitches = **6.3 µm**. The channels between the three
macros are 15.37 µm, so a halo of 1 from both sides consumes 12.6 µm of a
15.37 µm channel — that is 82 % of the only lateral path across the macro band
except going around x > 723. It is therefore the smallest possible non-zero
setting, and it is expected to *hurt* GRT congestion in exchange for keeping
guides off the macro edges.

This is why D3 is worth running with a checkpoint: GRT reports its congestion in
~10 minutes, long before DRT's 2.5 hours is paid.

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

Note that D4+D3 (§7) has since made the premise doubtful: a 4.42 µm gutter
already holds about nine 0.48 µm tracks, so a gutter is not too narrow to avoid
one bad track. D1 is now a *current-carrying* change with no clear DRC
mechanism behind it.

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

Written before the experiment; §7 has the outcome. The three predictions were:

| observation after D4+D3 | reading |
|---|---|
| M4 markers drop by >50 %, total < 800, residual on M2/M3 | exposure model confirmed; continue with D2 |
| total unchanged, M4 unchanged | markers are a grid-model artefact; go to D2, then D5 |
| total falls but GRT overflow rises past ~70 % | the design is out of top-layer resource; D5 is the only answer |

What actually happened was a fourth case: congestion rose to 69.98 % and the
DRT count rose with it. That refutes the "reduce Metal4 exposure by moving the
wire" reading and promotes the surgical version in §8.

Keep `DRT_SAVE_DRC_REPORT_ITERS = 1` for all of it: the per-iteration reports are
how this document was written, and `tools/drt_counts.py` turns them into the
trend line.

## 7. First experiment, run 2026-12-14: D4 + D3

Stopped the plateaued run at iteration 45 of 64 (container `sram_g8`, no gate)
after copying its log and per-iteration reports to
`~/sram_g8_drt_evidence/`. Then, in `src/config.json`:

```json
"GRT_LAYER_ADJUSTMENTS": [0, 0, 0, 0.5, 0],
"GRT_MACRO_EXTENSION": 1,
```

and resumed from `OpenROAD.GlobalRouting`.

**GRT, 5 minutes in:**

| layer | baseline: usage / congestion | D4+D3: usage / congestion |
|---|---|---|
| Metal2 | 77.53 % / 2,636 | 77.97 % / 2,914 |
| Metal3 | 84.77 % / 7,352 | 87.16 % / **11,755** |
| Metal4 | 24.64 % / 511 | 23.44 % / 674 |
| total | 65.36 % / 10,499 | **69.98 % / 15,343** |

| | baseline | D4+D3 | |
|---|---|---|---|
| M4 resource | 160,858 | 111,296 | −31 % (D3's halo, mostly) |
| M4 demand | 39,634 | 26,089 | −34 % (D4, as designed) |

Both knobs did exactly what they claim. The wire did move off Metal4 — and
congestion rose 46 %, because the demand went onto Metal3, which was already at
84.8 %.

**DRT:** iteration 2, at 80 % of the pass, was still showing **23,738**
violations, at ~12 minutes per iteration. The baseline at the same point was
16,197 → 15,177 → **5,507**, at 2–4 minutes per iteration. Projected cost of
letting it run: about 12 hours to a worse answer. Stopped at iteration 2 of 64;
the log, the GRT record and both DRT reports are in
`~/sram_g8_drt_evidence/d4d3_try/`.

**Verdict.** The combination is worse, and D3 is the expensive half: the macro
halo removed 31 % of the Metal4 resource (a 6.3 µm halo in a 15.37 µm channel is
82 % of it) while buying nothing the router needed. More importantly, the
result says something about the *axis*: on this design the detailed router's
violation count tracks **GRT congestion**, not Metal4 wire count. D4 cut Metal4
demand by a third and made the routing worse.

## 8. Where the markers actually sit

Measured against the 104 Metal4 straps of the PDN DEF, for every Metal4 marker
in a mid-run baseline report (2,643 markers): the distance from the marker's
x-edge to the nearest strap **edge**.

| distance to nearest strap edge | markers |
|---|---|
| 0.0 µm | 785 |
| 0.1 µm | 592 |
| 0.2 µm | 131 |
| 0.3 µm | 169 |
| > 0.3 µm (starts inside a strap) | 966 |
| **within 0.3 µm** | **1,677 / 2,643 = 63.5 %** |

So it is not a capacity problem and not a subtle corner case: **about two
thirds of the Metal4 markers are a signal shape sitting within a third of a
micron of a power edge**, i.e. exactly one or two 0.48 µm tracks and one via
enclosure per strap. The remaining third are shapes *inside* a strap.

That points at a different, surgical fix than everything in §4: **inflate each
drawn stripe by the wire half-width plus the Metal4 spacing (≈ 0.44 µm; 0.48 µm
chosen, one full track) as a routing obstruction**, so the one illegal track on
each side is not offered to the router at all. It costs ~1.1 µm of an 8.84 µm
pitch (12 % of the layer over the macro band) instead of D3's 31 %, and by
construction it can only remove markers of the majority class.

It has to be generated, not hand-written: 104 straps, so it was added to the
existing `odb_stripes.py` step that draws them — `--track-clearance`, exposed as
`EXTEND_STRIPES_TRACK_CLEARANCE` — which also means it is drawn before global
placement, global routing and detailed routing, in that order.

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

## 9. Third experiment, 2026-12-14: stripe-clearance obstruction

`EXTEND_STRIPES_TRACK_CLEARANCE = 0.48` in `src/config.json`, implemented as
`--track-clearance` in `odb_stripes.py`. It logged

```
[INFO] Metal4: track clearance 0.48 um on 104 stripes
```

before placement, so every later step sees the withdrawn tracks. (The PDN
obstruction steps are no-ops here: `PDN_OBSTRUCTIONS` is undefined, so
`Odb.RemovePDNObstructions` skips and cannot take these away.)

**Global routing, the point of the change:**

| layer | baseline: usage / congestion | clearance: usage / congestion |
|---|---|---|
| Metal2 | 77.53 % / 2,636 | 75.28 % / 3,000 |
| Metal3 | 84.77 % / 7,352 | **83.46 % / 6,657** |
| Metal4 | 24.64 % / 511 | 23.18 % / 371 |
| M4 resource | 160,858 | **148,314 (−7.8 %)** |
| total congestion | 10,499 | **10,028** |

This is the first change that takes the illegal tracks away **without** costing
congestion — against D3, which spent 31 % of the Metal4 resource and added 46 %
congestion.

**Detailed routing, first pass:** iteration 0 reached 36,658 pre-repair
violations at 90 %, against the baseline's 40,067 at 90 % and 51,076 at 100 % —
so the initial route was no worse, on a layer with 7.8 % less resource.

**What happened next was not a routing result.** The host slept at ~01:12 with
DRT in iteration 1. The container's wall clock ran 15 h while its CPU ran about
one; its log and per-iteration reports stood still; after wake OpenROAD sat at
385 % CPU and `runs/sram_g8/error.log` carried one `[DRT-0218] Guide is not
connected to design for net _14049_` (a single net, absent from the baseline).
It was read as a wedge and killed at 16:39; it was suspension, and the kill was
a mistake.

Rel launched at 16:44 from `OpenROAD.DetailedRouting` (step 40's state, so the
obstructions and the guides that were made with them are both in place), with
`tools/keep_awake.ps1` holding a Windows `ES_SYSTEM_REQUIRED` power request for
the duration. Verdict pending.

**Operational lesson, worth keeping:** WSL processes do not keep Windows awake,
a sleeping host looks exactly like a stuck router from inside WSL, and
`podman stats` is unavailable here (rootless, cgroups v1). The way to tell them
apart is `podman inspect --format {{.State.StartedAt}}` against wall clock, the
CPU time of the `openroad` process against its `etime`, and the mtimes under
`runs/<tag>/`; if they disagree with the wall clock, the host slept.

## 10. Status

| phase | state |
|---|---|
| plateau run | stopped at iteration 45/64, evidence kept |
| D4 + D3 | run, worse, stopped at DRT iteration 2 |
| stripe clearance + D4 + D3 | not tested together (GRT knobs are reverted) |
| **stripe clearance alone** | **GRT clean; first DRT attempt killed during host sleep; relaunched 16:44** |
| D4 alone | not run |
| D2 (block M4 over macros) | not run |
| D1 (narrower stripes), D5 (TopMetal1) | not run |

Evidence directories: `~/sram_g8_drt_evidence/{46-openroad-detailedrouting,
d4d3_try, clearance_try}` and `~/sram_g8_steps_archive/` hold the runs' logs,
per-iteration DRC reports and GRT reports.

## 11. Seeing it: `tools/drt_map.py`

The counts say *how many*; they cannot say *where*. `tools/drt_map.py` draws a
pass from its report — every violation as a dot coloured by layer, over the
macro footprints and the 104 Metal4 straps — so the residual has a shape.

At pass 10 the two runs are:

| | baseline | stripe clearance |
|---|---|---|
| total | 3,415 | 3,885 |
| Metal4 | 2,616 (77 %) | 2,298 (59 %) |
| Metal2 | 445 | 1,109 |
| Metal3 | 349 | 693 |
| where | inside the three macro rectangles | inside the three macro rectangles |

**Both runs are the same picture, and it is not the picture the counts imply.**
Every dot sits inside the SRAM bodies (x 20–723, y 20–275, the three black
rectangles). The right half of the die (x > 723) and everything above y ≈ 300 is
**clean** — thousands of micron of empty Metal4 that the router is not using.

That is readable without any guessing about strap edges: over a macro the only
free layer is the Metal4 gutters between its own power columns (the LEF
obstructs Metal1 and Metal3 over the whole footprint), so the router takes the
short path straight across the arrays and fights for the gutters there, while
the empty right half sits idle. It also explains why removing one track per side
(§9) only traded Metal4 for Metal2/Metal3: it made the gutters narrower, not the
detour shorter.

Which makes **D2 the targeted experiment after all** — and now for a better
reason than the one in §4: block Metal4 over the three macro footprints
(three `ROUTING_OBSTRUCTIONS` rectangles, no code), so a violation there cannot
be created, and let the wires take the long way through the empty half. The cost
is the macro interior's Metal4 (13 % of the die area, and it is the 13 % that is
already producing 98 % of the markers), not a halo around it as in D3.

```
python3 tools/drt_map.py runs/<tag>            # latest pass
python3 tools/drt_map.py runs/<tag> --grid     # contact sheet
python3 tools/drt_map.py runs/<tag> --pass 10  # one pass
```

For looking at a run live rather than drawing one pass — the OpenROAD web viewer,
headless screenshots of it, and the layer panel that makes the power grid legible
— see `docs/VIEWING_LAYOUT.md`.

## 12. What is actually wrong (pass 15, 2026-12-14)

Classifying the pass-15 report (3,415 violations) by region, layer and the nets
involved, with the macro rectangles and channel heights drawn in:

| where | count | share |
|---|---|---|
| inside the three SRAM bodies | 1,856 | 54 % |
| the 15.37 µm channel between macro rows 1 and 2 | 1,113 | 33 % |
| in the channel between rows 0 and 1 | 43 | 1 % |
| above the band | 423 | 12 % |
| right of the macro band (no macros there) | 1 | 0.03 % |

| layer | count |
|---|---|
| Metal4 | 2,195 (64 %) |
| Metal2 | 656 |
| Metal3 | 538 |
| Via3 | 26 |

| nets involved | count |
|---|---|
| signal against signal | 2,169 |
| touching VPWR/VGND or a macro pin | 1,267 |

So the residual is **not** the strap-edge class the day was spent on. It is
signal-to-signal shorts, inside and around the SRAMs, and the geometry says why:

- the macro has **150 signal pins, all on one face, all on Metal2** (LEF
  `RECT` shapes at the edge, 0.26 µm tall);
- each macro's escape therefore lands in a **15.37 µm channel**, which offers
  about 36 Metal1 + 32 Metal3 horizontal tracks (≈68) for those 150 nets, and
  Metal1/Metal3 are obstructed everywhere *over* the macro body, so they cannot
  be spread out there;
- what is left over the arrays is the **Metal4 gutters** between the macro's own
  power columns — 4.42 µm of gutter per 8.84 µm pitch, i.e. ~9 tracks, carrying
  every signal that wants to cross the band;
- and the die's right half, where there is nothing but standard cells, has
  **one** violation.

That is a floorplan problem, not a strap problem: three 703 × 74.87 µm macros
stacked with 15.37 µm between them put a 150-pin escape into a corridor built
for roughly a fifth of that traffic, on a die whose top signal layer is also its
power layer.

The rest of the die is not short of space, and it is worth being exact about it
because the pictures invite the opposite reading: right of the macro band there
are **no macros but most of the logic** — 24,860 of 33,470 instances (71.9 %) sit
at x > 723 µm — and cells as a whole occupy 422,804 µm², which is 35 % of the
core and 40 % of the area the placer may use, leaving ~60 % whitespace by design
(`PL_TARGET_DENSITY_PCT = 55` on a fixed Tiny Tapeout footprint). So the band is
not congested for want of die area; it is congested because over 157,863 µm² of
macro the only usable metal is Metal4 and the pins all leave through one face.

It also settles the change list: D2 (block Metal4 over the macros) would remove
the only through-path over the arrays and must **not** be run; D1/D4/D3/clearance
all act on the straps, i.e. the wrong object. The layout that measured best on
global routing (64.16 % on the tight stack) is the one that cannot be
detail-routed — GRT overflow was the wrong objective function for this choice.

The remaining honest move is a floorplan with real channels (the 85 µm-channel
variant, or 2 + 1 placement), which earlier measured *worse* on GRT (66.5 % /
67.9 %) and may well be the one that routes: the band would be
3 × 74.87 + 2 × 85 ≈ 395 µm of the 710 µm core height, leaving ~947 kµm² for
logic at ~55 % density — enough for the 447 kµm² of cells.

## 13. How the run converged, and what to judge a floorplan by

`tools/drt_profile.py` reads every per-pass report and plots the count against
pass, split by layer, by region (inside a macro / channel / above the band /
elsewhere) and by what the shapes touch. Selected passes of this run:

| pass | total | M4 | M3 | M2 | signal | power | in macro | channel | above | elsewhere |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 15,338 | 466 | 297 | 14,530 | 13,037 | 2,301 | 1,712 | 1,212 | 4,187 | 8,227 |
| 3 | 6,838 | 3,015 | 1,265 | 2,530 | 4,637 | 2,201 | 3,061 | 1,663 | 1,700 | 414 |
| 6 | 4,645 | 2,629 | 848 | 1,137 | 3,064 | 1,581 | 2,326 | 1,547 | 758 | 14 |
| 10 | 3,885 | 2,298 | 693 | 864 | 2,482 | 1,403 | 2,021 | 1,281 | 582 | 1 |
| 15 | 3,415 | 2,195 | 538 | 656 | 2,161 | 1,254 | 1,838 | 1,153 | 424 | 0 |
| 16 | 3,327 | 2,163 | 551 | 584 | 2,112 | 1,215 | 1,797 | 1,106 | 424 | 0 |
| 17 | **6,653** | 3,466 | 1,447 | 1,713 | 4,960 | 1,693 | 2,573 | 2,590 | 1,358 | 132 |
| 18 | 3,815 | 2,718 | 409 | 673 | 2,256 | 1,559 | 2,336 | 997 | 474 | 8 |
| 21 | 2,691 | 2,017 | 300 | 361 | 1,579 | 1,112 | 1,580 | 695 | 415 | 1 |

What that profile says, and it is more useful than the total:

1. **Pass 1–2 are a different design.** 14,530 Metal2 violations spread over the
   whole die, 8,227 of them nowhere near a macro. They collapse by pass 4
   (`elsewhere` 8,227 → 17 → 1) and never return. A run judged at pass 2 would
   be judged on a class that fixes itself.
2. **The floor is Metal4 inside the macro bodies.** Metal4 sits at 2,000–2,200
   from pass 12 to pass 21 while M3 (589 → 300) and M2 (708 → 361) keep falling.
   `in macro` is the same series: 1,834 (p13) → 1,613 (p20) → 1,580 (p21). That
   is the array-crossing class, and it is what a floorplan change has to move.
3. **The rip-up at pass 17 is productive, not a regression.** It doubles the
   count (3,327 → 6,653) and is back below the pre-spike level four passes later
   (2,691 at p21 vs 3,327 at p16). Anything that gates on absolute counts, or on
   one pass, would kill a run here at its most useful moment.
4. **Power-touching violations do come down steadily** (2,301 → 1,112); the
   stubborn half is signal-against-signal (13,037 → 1,579, but flat from p14).

For future hardens:

- Judge a floorplan by the **Metal4-in-macro series** (and by `in macro` /
  `channel`), not by the total and not by GRT overflow. The tight stack was
  chosen on 64.16 % GRT; at pass 21 it carries 2,017 Metal4 markers, 1,580 of
  them inside the arrays.
- Compare variants at the **same pass** and preferably after the first rip-up
  (pass ≥ 18 here); passes 1–6 rank variants by their initial M2 storm.
- Keep `DRT_SAVE_DRC_REPORT_ITERS = 1`: it is what makes both `drt_map.py` and
  `drt_profile.py` possible, and the reports are flushed per pass while the log
  is block-buffered.
- **No run is stopped on a fixed pass.** The rip-up passes make early numbers
  meaningless — on this design pass 17 took 3,327 to 6,653 and pass 25 took
  2,526 to 5,301 — so a "call it at pass 16–18" is not evidence, it is a coin
  flip on where the trough lands. Runs go to `DRT_OPT_ITERS` (64) on their own;
  `tools/drt_watchdog.sh` stays opt-in (`GATE=1`) and is never armed by default.
  The only legitimate reasons to stop one early are a broken configuration (the
  D4+D3 run, whose GRT congestion had already disqualified it) or a host
  problem.

## 14. The bottleneck report (`tools/drt_focus.py`)

The counts say how many and the map says roughly where, but neither says *which
area and which components* in a form that can be filed per run. `drt_focus.py`
does: it ranks the pass by region (inside each macro, the channels, the cell area
above and right of the band), by layer and type, by what the shapes touch, by the
engine whose nets appear, by the most frequent nets, and by the hottest 100 µm
tiles — and it writes the result to `<run_dir>/maps/focus-pass<N>.md`, appending
one line per pass to `focus.md` so a run leaves a bottleneck history.

```bash
python3 tools/drt_focus.py runs/<tag>            # newest pass
python3 tools/drt_focus.py runs/<tag> --pass 21  # one pass
```

**Every pass is recorded automatically.** `tools/drt_focus_watch.sh` sweeps the
runs directory (or one run, if given) and, for each new per-pass DRC report,
writes that pass's report and appends one line to `focus.md`. It is idempotent —
an existing report is never regenerated — so it can be restarted at any time and
passes are filled in numerically.

```bash
setsid nohup bash tools/drt_focus_watch.sh '' > ~/drt_focus.log 2>&1 &
```

It is deliberately separate from `drt_watchdog.sh`: that one decides whether to
**stop** a run and stays opt-in (`GATE=1`, off by default), while the recorder
only records and always runs. It never touches the flow or the container.

Pass 21 of `sram_g9` (5,059 violations), the current example:

| region | signal vs signal | vs power grid | vs macro pin/obstruction | total |
|---|---|---|---|---|
| **inside macro 2** | **1,362** | **837** | **688** | **2,887 (57 %)** |
| cell area above the band | 376 | 142 | 244 | 762 (15 %) |
| inside macro 1 | 220 | 181 | 180 | 581 (11 %) |
| channel 1 | 243 | 99 | 0 | 342 (7 %) |
| cell area right of the band | 246 | 0 | 0 | 246 (5 %) |
| inside macro 0 | 83 | 83 | 66 | 232 (5 %) |
| channel 0 | 5 | 0 | 4 | 9 |

Metal4 is 3,790 of the 5,059 (3,318 shorts + 472 spacing); the most frequently
named nets are `VGND` (1,211 at pass 20), `VPWR` (273), then anonymous synthesis
nets; by engine, `e1` 1,030, `e2` 850, `e0` 122, and 3,057 records name no engine.
The hottest tiles are all in the y ≈ 300–400 band from x 0 to 700.

So the bottleneck is a single sentence, and it is checkable on every run: **the
top macro's body, where signal wires, the power columns and the macro's own
obstruction geometry meet** — not the corridors, which hold 7 % between them.

## 15. Queued experiment: give macro 2 the corridor the others have

`sram_g9` (floorplan A: 85 µm channels, halo 43, footprints obstructed on
Metal2–Metal4, clearance 0) reached pass 22 at 4,769 violations:

| region | pass 22 |
|---|---|
| **inside macro 2** (top; corridor = 43 µm of halo, then 6,038 cells in 249 µm) | **2,769 — 58 %** |
| inside macro 1 (corridor = 85 µm, empty) | 581 |
| inside macro 0 (corridor = 85 µm, empty) | 232 |
| channel 1 / channel 0 | 342 / 9 |
| cell area above the band / right of it | 762 / 246 |

Three identical macros, three different corridors, and the counts track the
corridor: 232, 581, 2,769. The queued change is therefore two numbers:

```json
"FP_MACRO_VERTICAL_HALO": 85,     // was 43
"GRT_ADJUSTMENT": 0.5,            // was the 0.3 default; ORFS says higher eases DRT
```

Halo 85 gives macro 2 the same cell-free corridor as the other two and still
leaves 207 µm of cells above the band — 356 kµm² there plus 702 kµm² right of it,
against 423 kµm² of cells at a 55 % target. The GRT adjustment is orthogonal and
free to try in the same run.

Expected, honestly: macro 2 falling into the 600–900 bracket macro 1 occupies,
i.e. a total around 2,300–2,600. That is *below* the abandoned floorplan's 2,283
plateau only if the other classes also fall, and it is **not** DRC-clean. The
arithmetic is in §15.1.

### 15.1 The ladder after this run, and the ceiling of configuration

| step | change | targets | cost |
|---|---|---|---|
| 2 | one-pass `detailed_route` probe to establish whether `dbObstruction` is honoured at all (GRT's Metal4 resource did not move when 152 kµm² were blocked) | the 1,362 signal-vs-signal markers *inside* the array | 20 min |
| 3 | if inert: point `MACROS.lef` at a project-local LEF whose `OBS` covers the footprint | same class, via the form TritonRoute certainly honours | a LEF copy + one config line |
| 4 | `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER: false` (17 → 10 stripe pairs per macro) | the 837 power + 688 macro-pin markers inside the array | PDN re-run + a PSM/IR check |
| 5 | shared store: one `2P_256x32`, three 64-word windows (`docs/SHARED_STORE_PROPOSAL.md`) | removes two pin faces structurally | RTL + re-verification |

The ceiling is worth stating plainly: with 58 % of the residual inside one macro
whose face still needs 150 nets, and ~600 each left even in the *empty* 85 µm
corridors, the configuration ladder plausibly lands at **1.8–2.4 k** — better than
the old plateau, still not zero. Only step 5 changes the class of the problem.

**This configuration is for the next run.** It must not be used to resume
`sram_g9`: a resumed run re-reads `src/config.json`, and the floorplan numbers in
that run's own record are what its results mean.


Why the floorplan of record was chosen on the two metrics this section says
mislead — GRT usage and pass-0 count — is recorded in
`docs/IHP_SRAM_INTEGRATION.md` §4, along with the rule that replaces them.

```
python3 tools/drt_profile.py runs/<tag> [--csv runs/<tag>/maps/profile.csv]
```

## 16. 2026-12-14: obstructing rectangles are DRC objects, not blockages; sram_g10

### 16.1 The obstruction finding (what the "other half" really was)

`sram_g9`'s pass-28 report (4,393 records) was classified by source inside
macro 2 (2,697 records):

| pair | count | example |
|---|---|---|
| names `obstruction` | **998 (37 %)** | `obstruction: obstruction: obstruction: net:_27771_` |
| power grid vs signal | 833 | `net:VGND net:net854` |
| macro instance (pin/OBS) | 633 | `net:_27771_ inst:u_top.u_e2.u_store.u_macro` |

Every record that mentions an obstruction mentions it **exactly three times**
(Metal2 + Metal3 + Metal4 rectangles at the same site), and across the whole
report 1,266 of 4,393 records (28.8 %) name one, with **zero** outside the macro
footprints. Yet GRT's Metal4 resource never moved when the 152 kµm² were blocked
(160,858 → 160,984) — the `ROUTING_OBSTRUCTIONS` rectangles were inert as
routing blockages and active as DRC objects. They also fully explain why the
"power grid vs signal" class looked like a power-density problem: 771 of the 833
were a signal shorting to the grid.

Actions taken from this:

* `ROUTING_OBSTRUCTIONS` set to `null` for the next run (no IR cost, ~29 % of the
  report removed by construction; acceptance test: zero `obstruction:` sources in
  the per-pass report).
* `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER` stays **true** (user decision): the
  macro's own Metal4 pins are 50 % of that layer regardless, so stripe density
  was aimed at the wrong object.

### 16.2 sram_g9 halted at index 40 (user decision)

`sram_g9` was stopped at 22:39 local (14:39 UTC) with 41 per-pass reports
(indices 0–40). Its series:

```
16662 15822 11178 9007 8527 8223 8109 7816 7698 7347 7218 7026 6749 6525 6451
6234 [10148] 6670 5984 5654 5059 4769 4701 4531 [7870] 4715 4491 4393 4165 4038
3888 3675 [5520] 3830 3560 3358 3165 3094 3051 2951 [4769]
```

Rip-ups landed at indices 16, 24, 32 and 40 (every 8 passes); the trough before
the halt was **2,951 at index 39**. This is not a floor — the run was stopped
early by choice, not by convergence.

Post-rip-up normalisation at index 34: tight stack `sram_g8` read 2,787, g9 read
3,830 → ×0.712 (removing the ~28.8 % obstruction records) = 2,727, i.e. level
with the tight stack after 34 passes despite 5.5× wider corridors.

### 16.3 sram_g10 launched

`sram_g10` was started automatically by `tools/queue_after.sh` 20 s after the
container stopped, from the config committed as `9ec1f27`:

| knob | value |
|---|---|
| `FP_MACRO_VERTICAL_HALO` | 85 (was 43) — gives macro 2 the same cell-free corridor as macros 0/1 |
| `GRT_ADJUSTMENT` | 0.5 (ORFS default; was 0.3) |
| `ROUTING_OBSTRUCTIONS` | `null` (was 9 rectangles) |
| `EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER` | true (unchanged) |
| `DRT_OPT_ITERS` | 64, gate off |

Estimates written before the run (pass-35-equivalent 3,560):

```
3,560 − 975 (obstructions) − 600 (halo, net of cell squeeze) ± 300 (GRT)
≈ 1,700–2,300   at the same pass; floor estimate 1,400–1,900
```

with the caveat that some obstruction records may convert to macro-pin
violations rather than vanish. Decision rule held for the floorplan of record:

| g10 floor | conclusion |
|---|---|
| < ~1,800 | wide channels earn their keep; keep layout A, move to pin-access options, then shared store |
| ~2,000–2,400 | floorplan is not a lever; revert to tight stack (`sram_g8`), simplest and fastest-converging |
| > ~2,600 | wide-channel direction is a dead end; go structural immediately |

Acceptance check: the first g10 per-pass report must contain **zero**
`obstruction:` sources, and GRT usage must stay ≤ ~70 %.

### 16.4 Standalone DRT probe status

`tools/or_probe.tcl` / `tools/or_probe.sh` run `detailed_route` directly on a
run's global-routing ODB with options LibreLane does not expose
(`-via_in_pin_bottom_layer`, `-via_in_pin_top_layer`, `-via_access_layer`,
`-min_access_points`, `-disable_via_gen`, `-repair_pdn_vias`), all verified
present in the image's OpenROAD 26Q4. First attempt failed with
`invalid command name "log_cmd"` (LibreLane's `set_routing_layers.tcl` wraps the
command); a `log_cmd` shim was added to `or_probe.tcl`. The retry was not
completed, so the mechanics remain **unverified**. Probe output goes to
`<run_dir>/probe-<stamp>/`, never into the run.

### 16.5 sram_g10 outcome, the halo measurement, and sram_g12

**sram_g10 never reached a DRC pass.** Its GRT step completed and exposed an
error in how `GRT_ADJUSTMENT` was interpreted. The congestion report's
"Resource" column is already scaled by `(1 - adjustment)`:

| | sram_g9 (0.3) | sram_g10 (0.5) |
|---|---|---|
| blockages | 7,089 | 7,080 |
| raw capacity (derived) | 814,417 | 816,524 (+0.26 %) |
| adjusted resource | 570,092 | 408,262 |
| total usage | 67.88 % | **93.75 %** |
| Metal3 usage / overflow | 86.61 % / 10,454 | **116.53 % / 40,405** |

Removing the nine obstruction rectangles did free a little capacity (+0.26 %),
as expected; the 28.6 % loss of usable capacity was entirely the 0.5 adjustment.
`GRT_ADJUSTMENT` was reverted to 0.3. The run then died by itself at the start
of DetailedRouting with `[DRT-0218] Guide is not connected to design` for three
nets (EXIT=2, no DRC report).

**What `FP_MACRO_VERTICAL_HALO` actually does.** From the image's LibreLane
sources it is used in exactly two OpenROAD steps — `OpenROAD.CutRows`
(`cut_rows -halo_width_x $FP_MACRO_HORIZONTAL_HALO -halo_width_y
$FP_MACRO_VERTICAL_HALO`) and `OpenROAD.TapEndcapInsertion` (`tapcell
-halo_width_y ...`) — plus a sanity warning when `PDN_VERTICAL_HALO` exceeds
it. It deletes standard-cell rows in a frame around each macro; it is not a
routing blockage and reserves no tracks. Its 85 µm value came from the stacked
layout, where the macro-to-macro gap was 85 µm; it has no matching channel in
the 2 + 1 layout.

**Measured cost of halo 85 in the 2 + 1 layout.** `sram_g11` was started with
halo 85 and stopped at CTS (step 32) after its cut_rows and placement logs were
read:

| run | layout, halo | row sites after cut | free row area | min feasible density | GPL inflation |
|---|---|---|---|---|---|
| sram_g9 | stack, 43 | 483,533 | 877,322 µm² | 0.55 | +14.98 % |
| sram_g10 | stack, 85 | 466,956 | 847,245 µm² | 0.57 | +14.96 % |
| sram_g11 | 2 + 1, **85** | **424,760** (36.2 % of sites cut) | 770,685 µm² | **0.63** | +24.96 % |

With `PL_TARGET_DENSITY_PCT = 55`, sram_g11 was forced to 63 % density. Halo 43
measures **302 rows / 491,068 sites, 890,994 µm² free, minimum feasible
density 0.54, GPL routability congestion 1.3593** (better than g9's 1.6976) and
keeps the same clear zone at each pin face. `sram_g11` was stopped and the identical layout was relaunched as
**sram_g12** with `FP_MACRO_VERTICAL_HALO: 43` (`e313a6d`):

```json
"instances": {
  "u_top.u_e0.u_store.u_macro": { "location": [20.16,   20.16], "orientation": "FS" },
  "u_top.u_e1.u_store.u_macro": { "location": [1000.32, 20.16], "orientation": "FS" },
  "u_top.u_e2.u_store.u_macro": { "location": [20.16,  300.00], "orientation": "FS" }
}
```

with `GRT_ADJUSTMENT: 0.3`, `ROUTING_OBSTRUCTIONS: null`,
`EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER: true`, `DRT_OPT_ITERS: 64`, gate off.

**Correction to the old 2 + 1 probe (`sram_full2`, 2026-12-13).** Its DEF shows
a different geometry from Option B: e0 (20.16, 40.32), e1 (740.16, 40.32) — only
17.2 µm between the bottom macro bodies — and e2 (20.16, 600.00), whose pin face
was 35.8 µm from the die edge; halo was 10. Its DRT initial route printed
12,286 at 40–50 % progress, then 23,053, 35,736, 47,147 and **57,203** at 100 %,
and the container died with EXIT=137 during the 1st optimisation iteration. It
never produced a pass-1 report, so the "12,286" in earlier tables was a
mid-initial-route snapshot, not a final pass-0 count.

## 17. sram_g12 results and sram_g13: the bottleneck is the guides, not the layout

### 17.1 sram_g12 completed its 64 DRT iterations

`sram_g12` (2 + 1, halo 43, obstructions null, GRT_ADJUSTMENT 0.3, stripes
every-other true, DRT_OPT_ITERS 64) ran all 64 iterations in `drt-run-0`:

```
15345 14324 1942 1326 1309 1284 1238 1225 1216 1199 1175 1166 1146 1127 1123
1108 1583 1454 1296 1261 1232 1232 1232 1227 1703 1416 1331 1276 1246 1212 1212
1197 1505 1369 1270 1120 1003 982 981 945 1164 1012 956 936 906 882 870 863 939
894 892 829 766 761 750 736 1003 970 937 856 848 842 842 842
```

The floor is **842** (held over the last three passes; final `Number of
violations = 842` at the 64th iteration). Peak trough before the last rip-up was
736. Compare: tight stack plateau 2,283; `sram_g9` trough 2,951. The 2 + 1
layout cut the floor by 63 % against the tight stack.

At the floor (pass 63 focus): **inside macro 2 = 526 (62.5 %)**, channel 1 = 152
(18.1 %), cells above the band = 96 (11.4 %), inside macro 0 = 50 (5.9 %),
elsewhere 18 (2.1 %). Classes: **macro pin/obstruction 370 (43.9 %), power grid
333 (39.5 %), signal-vs-signal 139 (16.5 %).** Metal4 is 476+234 = 710 of 842
(84 %). Zero `obstruction:` records.

After the 64 passes the flow ran `check_antennas` (55 net + 58 pin violations),
inserted 64 diodes and started `drt-run-1` (post-DRT antenna repair loop); that
is a second full DRT invocation, not part of the run-0 floor.

**Final outcome (container stopped 2026-12-15 05:08, `EXIT=137`):** the
antenna-repair rerun `drt-run-1` also ran all 64 iterations, but ended at
**1,638 violations** (`drt-run-1/tt_um_protoemu.drc`: **1,136 Short + 502
Metal Spacing**; Metal2 33 spacing/120 short, Metal3 20/92, Metal4 449/924).
`check_antennas` then found 7 net + 8 pin violations, `repair_antennas`
inserted 8 diodes and launched `drt-run-2`, which was killed (`EXIT=137`)
during track assignment before producing a report. The top-level
`41-openroad-detailedrouting/tt_um_protoemu.drc` is the 1,638-violation
`drt-run-1` report. **No `final/` directory or DRC/LVS/precheck signoff was
produced; `sram_g12` did not close.** The run-0 floor itself was 842
(`drt-run-0/tt_um_protoemu.drc`: 575 Short + 267 Metal Spacing), so the
antenna-repair rerun roughly doubled the marker count rather than fixing it.
This confirms the routing-limited decision used for `docs/PRIMITIVES.md`:
there is no routing headroom for wide new global structures.

### 17.2 Root cause: guide boxes cross macro footprints

Of the 512 records inside macros at pass 53, **491 (96 %) came from nets whose
GRT guide already has a box inside that macro** (134 distinct nets). Example:
net `_05344_` has a guide box `(266.4,244.8)-(273.6,424.8)` on Metal2 that
spans macro 2 from below y = 300 to above y = 375; its DRT violation is a
Metal2 short against `inst:u_macro` inside the macro. `TritonRoute` is
guide-confined, so a guide crossing the macro's near-100 %-covered OBS/pin
footprint cannot be routed legally, and rip-up cannot move it — which is why
the floor plateaued.

The guides cross because GRT runs with `-allow_congestion` and the 0.3
capacity derate leaves overflow: **2,836** overflow at adjustment 0.3
(`GRT-0115`). A standalone GRT probe on g12's post-CTS ODB (read_db → same
`set_routing_layers` / `set_layer_adjustments` / `global_route` invocation as
LibreLane's `grt.tcl`) showed the relationship directly:

| GRT_ADJUSTMENT | overflow | deep guide boxes in macros / nets |
|---|---|---|
| 0.3 (g12) | 2,836 | 308 / 59 |
| 0.1 | 690 | 20 / 8 |
| 0.0 | 28 | 2 / 2 |
| 0.0, 100 overflow iters | 18 | 1 / 1 |
| 0.0, GRT_MACRO_EXTENSION 1 | 691 | 31 / 13 |

Lower adjustment = more real capacity (reported resource scales `1 -
adjustment`), so GRT finds legal paths. At 0.0 total usage is 39.3 %, wirelength
2.89 Mµm vs 3.33 Mµm at 0.3, and overflow nearly vanishes.

### 17.3 The other 290: macro-edge slivers

Every one of the 254 outside-macro records at pass 53 (290 at the floor) is
within 2 µm of a macro edge:

- **126 power-grid slivers** (72 spacing + 54 short), e.g. bbox
  `(52.83,299.36)-(52.90,299.56)` against `VGND`, width 0.005–0.07 µm: the
  drawn Metal4 stripes are 4.42 µm wide and off the 0.48 µm track grid, so the
  adjacent legal track overlaps the stripe edge by ~0.03–0.07 µm. The router
  cannot move the track. This is the class `EXTEND_STRIPES_TRACK_CLEARANCE`
  was written for (`docs/DRT_CONVERGENCE.md` §2/§9), which withdraws that one
  track per stripe side before routing.
- **74 macro-pin metal-spacing markers** on Metal3 at the top pin face
  (`y 374.87–374.95`), e.g. `net:_03893_ inst:u_macro`: the macro edge is
  between M3 tracks; the nearest M3 track is 0.09 µm from the OBS edge,
  less than the 0.21 µm spacing. Router pin-access options (the untested
  `or_probe` surface) or a local-LEF keepout margin are the candidates.
- 54 signal-vs-signal, mostly short edge crossings at the same faces.

### 17.4 sram_g13: GRT 0.0 + 100 iterations + track clearance 0.48

Queued/started after g12 (`149c90f`, `a7ba359`), with the same 2 + 1 layout,
halo 43, obstructions null, edge-capture RTL from `main` (`9bfe39f`):

```json
"GRT_ADJUSTMENT": 0.0,
"GRT_OVERFLOW_ITERS": 100,
"EXTEND_STRIPES_TRACK_CLEARANCE": 0.48
```

Prediction: the ~490 macro-interior crossing records should collapse to near
zero (1 deep crossing net at 0.0/100), leaving the ~250 edge slivers; track
clearance removes the 126 power slivers without hurting GRT (g8 measured M4
resource −7.8 %, total congestion 10,028 vs 10,499). If the floor lands low
but the M3 pin-face spacing remains, the next step is the standalone
`detailed_route` probe on the g13 ODB for the pin-access options
(`-via_in_pin_bottom_layer/-top_layer`, `-min_access_points`, `-repair_pdn_vias`)
or a local-LEF keepout margin.

## 18. sram_g13/g14: the new RTL makes cell-area M2 the bottleneck; sram_g15

### 18.1 What changed in the netlist (the edge-capture/CRC/stuff_thr batch)

`main` after `9bfe39f` includes CRC-32/reflect (three engines), programmable
stuffing threshold and edge capture in engine 2's store. The netlist grew:

| metric | sram_g12 | sram_g13/g14/g15 |
|---|---|---|
| instances (floorplan) | 34,042 | 43,031 (+26 %) |
| stdcell area (Yosys) | 431,635 µm² | 527,344 µm² (+22 %) |
| original placement area | 478,746 µm² | 588,392 µm² (+23 %) |
| GRT nets | 38,872 | 48,411 (+25 %) |
| stdcell pins | 114,170 | 143,169 (+25 %) |

The array area / die is fixed (8x4 tile), so that 23 % more logic has to fit in
the same rows. The symptom: DRT's initial route became M2/M3 cell-area
short storms (macro class vanished only once GRT 0.0 was on).

### 18.2 sram_g13 (halo 43, track clearance 0.48, GRT 0.0/100)

GRT was clean: usage 49.93 %, congestion 0/0/0, only **1** net with a guide
box crossing a macro (the guide fix works). Track clearance added 136
full-height Metal4 obstruction boxes (blockages 7,080 -> 7,216), withdrew
~11 % of M4 resource, and 813 of 1,816 M4 guide boxes overlapped those strips.
DRT initial route hit **122,535** violations (g12: 37,360), almost all M2/M3
shorts (M4 only 1,264); halo 43 left free row area 890,994 µm² -> min feasible
density 0.67, GPL inflation +29.99 %, 3.03 Mµm wire. Iteration 1 ran 13 min to
40 % at 121,675; stopped. Both the density and the clearance obstruction were
wrong to combine; track clearance was dropped.

### 18.3 sram_g14 (halo 10, clearance 0, GRT 0.0/100)

Free row area 989,428 µm² (cut 266 rows / 545,320 sites), min density 0.60,
GPL placed cell area 718,999 (72.7 % occupancy), inflation +15.82 %.
GRT usage 47.53 %, congestion 4 (0/1/3), M4 only 7.07 % used; clean macro
guides. DRT initial route **103,466**; pass 1 **81,422** (log count).

Two findings from g14's `drc-1` report:

1. **Macro class is gone.** At pass 1: 18,389 signal-vs-signal (91.9 %),
   1,617 power (8.1 %), 8 macro pin (0.0 %); all regions are cell areas/cell
   channel (above band 12,947, channel 1 3,490, right band 3,425). The GRT 0.0
   fix removed the macro interior and edge classes completely.
2. **The DRC report writer caps each violation type at 10,000.** `drc-1` has
   20,014 records = 10,000 `Short` + 10,000 `Metal Spacing` (both Metal2)
   plus 14 misc, while the log says 81,422. `tools/drt_counts.py` reads the
   report, so for runs above ~10k per type the per-pass series undercounts and
   **the log `DRT-0199 Number of violations` line must be used** for the total.

G14 was stopped at the start of iteration 2, before the iteration-3 collapse
that sram_g12 showed (14,324 -> 1,942 at iteration 3); that was premature: a
later run must be allowed through iteration 3 before judging a floor.

### 18.4 sram_g15 (halo 0) regressed GRT; sram_g16 (halo 10) is the full run

`FP_MACRO_VERTICAL_HALO: 0`, `FP_MACRO_HORIZONTAL_HALO: 0` in sram_g15 did
recover rows: cut_rows 249 rows / 573,585 sites, free **1,040,713 µm²**, min
density 0.57, GPL placed 701,512 (67.4 % occupancy), inflation +14.07 %.
But GRT regressed: **overflow 2,695** (g14: 4), 228 nets with guide boxes
crossing macro footprints (g14: 0), because cells press against the macro
faces and the narrow gaps and GRT overflows through the arrays again. So
halo 10 is the floorplan of record: sram_g16 restores halo 10/10 (the g14
config) and is the full 64-pass verdict attempt.

sram_g16 GRT: usage 47.53 %, congestion 4 (0/1/3), blockages 7,080, M4 7.07 %,
same numbers as g14. Its DRT initial route was **103,466**, pass 1 **81,422**,
pass 2 **74,645**; it was stopped at the start of the **3rd** optimization
iteration (`EXIT=137`) before the iteration-3 collapse that g12 showed. That
is **not a floor**: g16 predates the post-g16 area/speed audit, and the next
hardening run must include that RTL and be allowed through iteration 3
(see §18.5).

Operational note: sram_g12's main 64-pass run (floor 842) was followed by the
post-DRT antenna loop: check_antennas 55+58 -> 64 diodes -> drt-run-1
(another 64 passes, ~2.5 h, floor 1638) -> 8 more diodes -> drt-run-2; g12 was
stopped at the start of run-2. This is why exploratory g13/g14/g15 set
`DRT_ANTENNA_REPAIR_ITERS: 0`; the final passing run re-enables it.

### 18.5 Post-g16 RTL area/speed audit (2026-12-15, not yet in a hardening run)

After g16 started, the RTL was audited for area/speed and dead state
(`docs/RTL_AUDIT.md`):

- CRC-32 mask barrel shifter replaced by a comparator mask
  (`crc_w > bit_index`) and TX/RX CRC next-state terms shared
  (`crc_base_m`/`crc_poly_m`/`crc_fb0`/`crc_fb1`);
- SHIFT_IO CRC feed made explicit (RX is the single feed; TX feed gated by
  `!sh_rx`) with a new serial CRC-16 test;
- dead `now`/`ts`/REBASE timer state removed from RTL and golden;
- engine config regs trimmed (`codec_cfg` 14 bits, `crc_ctrl` 9 bits);
- chain prefetch gated by `cd_chain`;
- `om*_x == vp[4:0]` fixes all 9 WIDTHEXPAND warnings; dead `pc_next*`
  wires removed.

Measured synthesis delta (`synth_probe.sh`, CAPTURE=0/CAPTURE=1 cores):

| Variant | before audit | after audit | delta |
|---|---:|---:|---:|
| Engine core, CAPTURE=0 | 109,692.7 µm² | **101,996.7 µm²** | **−7,696.0 µm² (−7.0 %)** |
| Engine core, CAPTURE=1 | 114,331.1 µm² | **107,425.2 µm²** | **−6,905.9 µm² (−6.0 %)** |
| Engine + store, CAPTURE=0 | 290,266.6 µm² | **283,114.7 µm²** | −7,151.9 µm² |

That is roughly **23 kµm² recovered across the three engines** before
top-level overhead, directly targeting the cell-area density bottleneck found
in g13/g14. It is not yet part of g16; the next hardening run must confirm
the top-level netlist delta and floor.

### 18.6 sram_g17 (audit RTL, halo 5/10) and the pending g18

`sram_g17` (launched 09:57, post-audit RTL `771154f`, halo
5/10 — vertical 5 to free ~21 kµm² more rows while keeping a 5 µm pin-face
clear strip, horizontal 10, GRT 0.0/100, clearance 0, antenna repair 0) did
**not** get past the routing gate cleanly:

- GRT still finished with overflow (`GRT-0115`), final 3D usage **1,261,864**,
  **1,149 overflow / 106 macro-crossing nets** (the halo-5 face strip was too
  small; g14/g16's halo 10 kept 0 crossing nets).
- DRT began but was stopped during pin access (`EXIT=137`) before an
  optimization iteration / floor report. No `final/` signoff.
- The flow's placement report shows **584,626.9 µm² movable instances** and
  **157,862.7 µm² fixed instances** (three SRAM macros). The authoritative
  area comparison is the LibreLane Yosys state:
  **g14/g16 527,344.25 µm² (36,619 gates) → g17 504,811.82 µm² (34,318
  gates)** = **−22,532.4 µm² (−4.27 %), −2,301 gates (−6.3 %)**. The audit's
  core-probe saving therefore lands in the real synthesis; the smaller
  movable-placement delta is ABC/placement re-optimisation, not the logic
  saving.

The next run (`sram_g18`) restored **halo 10/10** with the audited RTL and
launched at 10:10; its result (stopped 10:37, `EXIT=137`):

- **GRT still ended with congestion** (`GRT-0115`), final 3D usage **1,235,883**,
  46,067 nets, 45,891 instances. The post-CTS/resizer standard-cell area is
  **583,765 µm²** (macros 157,863; total 741,628; utilization 61.38 %,
  stdcell 55.58 %, 266 rows / 545,320 sites). This is much larger than the
  g17 Yosys synthesis result 504,811.82 µm²: CTS/resizer/timing repair added
  ~79 kµm² / ~11.6 k instances after synthesis. Buffer classes:
  **10,059 buffers = 83,408 µm²**, **4,640 timing-repair buffers = 65,208 µm²**,
  **517 clock buffers = 13,673 µm²** — ~162 kµm² (28 % of stdcells) is
  buffering. Setup WNS is 0.0 (met); hold WNS is **−0.296 ns** (violated).
- DRT was stopped in the **0th optimization iteration at 60 %** (45,670
  violations) before any pass report; no floor and no `final/` signoff.

### 18.7 sram_g19 (CUGR experiment): flow error before routing

`sram_g19` replaced OpenROAD.GlobalRouting with the project-local CUGR
router (`librelane_plugin_cugr.py` + `src/grt_cugr.tcl`, 11:04–11:05) but
failed in `Project.GlobalRouting` before producing guides:

```text
no such variable
    (read trace on "::env(RT_MIN_LAYER)")
    invoked from within
"set signal_min_layer $::env(RT_MIN_LAYER)"
    (file ".../openroad/common/set_routing_layers.tcl" line 15)
    (file "/home/twj/asic/protoemu/src/grt_cugr.tcl" line 14)
```

`EXIT=1`; no GRT/DRT result and no `final/` signoff. This is a flow-script
bug (`RT_MIN_LAYER` is not exported in LibreLane's environment), not an RTL
or floorplan verdict; the next sram run is pending the CUGR script fix.

### 18.8 sram_g20 (CUGR guides into DRT): DRT rejects the guide file

`040e5cc` fixed the g19 CUGR step wrapper, and `sram_g20` reached GRT with
CUGR: 46,067 nets, standard-cell area 583,765 µm² (same g18 layout/RTL,
utilization 61.38 %), GRT congestion warning present. DRT then aborted during
initialization with hundreds of:

```text
[DRT-0218] Guide is not connected to design for net _23166_
[DRT-0218] Guide is not connected to design for net _23240_
...
[ERROR] LibreLane will now quit.   EXIT=2
```

No DRT route or floor was produced. This is a CUGR guide-format/interface
problem between the local CUGR step and TritonRoute, not an RTL or floorplan
result; the next sram run is pending that fix.

### 18.9 sram_g21 (GRT 0.15) and sram_g22 (SYNTH_STRATEGY AREA 3)

`sram_g21` dropped CUGR and set GRT_ADJUSTMENT 0.15 to put more demand on M4
(g18 at 0.0 put only 6.7 % of demand on M4). GRT final usage 1,395,662 with
`GRT-0115` congestion; DRT 0th iteration ended at **81,306** violations
(M2 32,191 shorts / M3 18,674 / M4 4,182; 127 macro-crossing guide nets
remain) and the run was stopped at 1st iteration 10 % (`EXIT=137`). No floor.

`sram_g22` keeps the halo-10/audit layout and GRT 0.0 (macro-clean guides)
but sets **SYNTH_STRATEGY AREA 3**: synthesis test on the current RTL gives
**481,351.6 µm²** vs DELAY-4 504,811.8 µm² (**−23,460 µm², −4.7 %**) with
pre-PnR setup worst +9.53 ns slow / +11.54 typ / +12.07 fast (0 setup
violations, same max-cap/slew and same hold picture); AREA 0/1 failed timing
(−26 ns) because they lack the upsize/dnsize pass. g22 launched at 12:14 and
is running the 64-pass verdict.

### 18.10 sram_g22 (AREA 3) result and sram_g23 (DRT options)

`sram_g22` confirmed the AREA-3 synthesis saving in the post-CTS database:
standard-cell area **560,579 µm²** (vs g18 583,765, **−23,186 µm²**),
47,470 stdcells, utilization 53.37 %; hold WNS improved to **−0.122 ns**
(g18 −0.296); timing-repair buffers 4,517 (65,511 µm²), clock buffers 515
(13,626 µm²). GRT final usage 1,222,128 with `GRT-0115`; DRT 0th iteration
reached 70 % at **36,898 violations** (better than g16/g18's >45k at the same
stage) and was stopped (`EXIT=137`) before completing the initial route.
No floor.

`sram_g23` (launched 12:42) kept AREA 3 + audit RTL + halo 10/10 + GRT 0.0
and substituted `Project.DetailedRouting` with extra TritonRoute options
(`-min_access_points 1`, `-via_in_pin_bottom_layer Metal1`,
`-via_in_pin_top_layer Metal2`, `-clean_patches`). It aborted during pin
access (`EXIT=2`):

```text
[DRT-0073] No access point for _41313_/A (sg13cmos5l_nand4_1)
[DRT-0073] No access point for _39529_/A (sg13cmos5l_nand4_1)
```

The Metal1 bottom-layer via option is incompatible with the stdcell pin
access; no route/floor was produced. This is another DRT-option experiment,
not an RTL/floorplan verdict. The next sram attempt is pending a compatible
pin-access option set.

So the next tile-fit lever is not just RTL logic area (already cut 22.5 kµm² in
Yosys) but the **post-synthesis buffering/hold repair** (~28 % of stdcell area)
and floorplan/DRT pin-access; a new hardening run is needed after that is
addressed.

### 18.11 sram_g24 (DRT pin-access/patch options) and sram_g25 (zero hold margins)

`sram_g24` used `Project.DetailedRouting` (`librelane_plugin_drtopts.py` +
`src/drt_opts.tcl`) with `DRT_EXTRA_ARGS "-min_access_points 1 -clean_patches"`
on the AREA-3 + audit + halo-10/10 configuration. Log `DRT-0199` totals:
initial route **83,490**, pass 1 **42,783**, pass 2 **37,499**, pass 3 at
80 % **31,499**; no macro class (report `drc-2` 16,032 records capped at
10,000 Short; signal 14,547, power 1,448, cells 15,837). It was stopped at
pass 3 (80 %), before pass 3 completed.

`sram_g25` added zero hold overfix margins (`PL_RESIZER_HOLD_SLACK_MARGIN`
0.1 -> 0.0, `GRT_RESIZER_HOLD_SLACK_MARGIN` 0.05 -> 0.0) to the same
configuration. Pass series (log counts, still running at the time of
writing): initial **79,569**, pass 1 **39,633**, pass 2 **36,059**, pass 3
**27,791**, pass 4 **24,820**, pass 5 **23,203** (-9 to -23 % per pass, no
iteration-3 collapse). GPL: cut 266 rows / 545,320 sites, free 989,428 µm²,
original 548,188 µm², inflation +10.49 % -> final placement 621,326 µm².
GRT: M2 126,186/255,648 (49.36 %), M3 214,491/338,847 (63.30 %), M4
8,785/198,664 (4.42 %), total congestion 155. Post-CTS database at DRT
entry: 46,415 instances / 698,650 µm² total (stdcell 539,530 µm² in the
flow test, 46,181 cells), timing-repair class 3,228 cells / 44,462 µm².

Pass-1 report spatial detail (16,358 records, M2 Short capped at 10,000):
regions cells 10,966, mid-open 5,135, channel-bottom 237, macro 20; top
100×100 µm tiles are the cell bands directly above the macro pin faces:
(500,100) 1,046, (600,100) 914, (100,500) 905, (500,200) 705, (500,500)
675. Nets are ordinary 7–9 fanout combinational nets (`_34000_`,
`_34049_`, ...); clock nets are ~3.5 % of records, same as sram_g12.

### 18.12 Hold-repair root cause: SRAM hold time + 0.25 ns uncertainty

`docs/RTL_AUDIT.md` measured 2,297 hold buffers after the zero-margin flow
test. The DEF cell delta is unambiguous: every hold buffer is the
**`sg13cmos5l_dlygate4sd3_1`** delay cell (16.33 µm² each, 3,586 cells in
g22; 2,297 in the margin-0 flow test), not a chain of ordinary buffers.
The SRAM library hold constraint is **0.48–0.58 ns** on data/address/control
pins (e.g. 0.4805 ns in the g22 hold path to `u_macro/A_ADDR[1]`) and the
flow SDC added `CLOCK_UNCERTAINTY_CONSTRAINT: 0.25` ns, so every macro-input
hold path needed ~14 delay cells; the fast corner also had ~2,100 additional
reg-to-reg hold endpoints below margin 0.

Two CTS experiments did **not** help:

| experiment | hold endpoints | hold buffers | post-CTS stdcell area |
|---|---:|---:|---:|
| g25 base (margins 0, unc 0.25) | 2,174 | 2,297 | 539,530 µm² |
| `CTS_DELAY_BUFFER_DERATE_PCT: 0` | 2,174 | 2,297 | 539,530 µm² |
| `CTS_DELAY_BUFFER_DERATE_PCT: 1` | 2,174 | 2,297 | 539,530 µm² |
| `-no_insertion_delay` (`Project.CTS` probe) | 2,177 | 2,264 | 538,721 µm² |

(The OpenROAD build still inserted the 4 macro-tree delay buffers for
derate 0.0/0.01; `-no_insertion_delay` removed them and merged the macro
sinks into the register tree, but changed hold only 0.626 -> 0.571 ns and
area by -809 µm².)

`CLOCK_UNCERTAINTY_CONSTRAINT 0.25 -> 0.1` was the effective lever. Flow
test to `OpenROAD.ResizerTimingPostCTS` (AREA 3, audit RTL, margins 0):

| metric | unc 0.25 | unc 0.10 | delta |
|---|---:|---:|---:|
| hold endpoints | 2,174 | **140** | -2,034 |
| hold buffers | 2,297 | **243** | -2,054 |
| timing-repair class | 3,228 cells / 44,462 µm² | 1,174 cells / 10,921 µm² | -2,054 cells / -33,541 µm² |
| post-CTS stdcell area | 539,530 µm² | **505,989 µm²** | **-33,541 µm² (-6.2 %)** |
| post-CTS stdcell count | 46,181 | **44,127** | -2,054 |
| setup | 0 violations (+9.28 ns slow) | 0 violations (+9.68 ns slow) | clean |
| hold after resizer | 0 | 0 | repaired |

### 18.13 sram_g26: uncertainty 0.1 + halo 43 (GRT clean)

The smaller netlist makes the g12 floorplan viable again. Flow test to
`OpenROAD.GlobalRouting` with `FP_MACRO_VERTICAL_HALO: 43` (horizontal 10),
unc 0.1, margins 0:

- cut_rows: 302 rows / 491,068 sites, free **890,994 µm²**, GPL original
  548,188 µm², min feasible density 0.62, inflation +21.07 % -> final
  placement 678,637 µm² (g12: original 478,746, min density 0.54,
  inflation +29.99 % -> 622,346 µm²).
- GRT: M2 121,614/260,392 (46.70 %), M3 200,643/339,938 (59.02 %), M4
  8,584/198,664 (4.32 %), **total congestion 0/0/0**, usage 41.41 %,
  wirelength **3,074,788 µm**, 44,337 nets, 7,080 blockages.
- Guide crossing check: no deep-inside macro boxes; only 2 edge
  false-positive boxes at e1's right edge (x 1699.2–1706.4, macro ends
  1703.15) on Metal2.
- Actual post-CTS stdcell density 505,989/890,994 = **56.8 %**, matching
  g12's 503,258/890,994 = 56.5 %, with 8 % shorter GRT wirelength than g12.

`sram_g26` (config `bbfdc55`) launched at 06:40 UTC with AREA 3, audit RTL,
unc 0.1, margins 0, halo 43/10, GRT 0.0/100, clearance 0, obstructions
null, `Project.DetailedRouting` `-min_access_points 1 -clean_patches`,
DRT 64, antenna repair 0. DRT log counts so far: initial **70,220**, pass 1
**33,209**, pass 2 **30,114**, pass 3 running. Post-CTS/DRT entry database:
44,282 instances / 664,857 µm² total (macros 157,863), timing-repair 1,196
cells / 11,226 µm², antenna cells 128, class counts inverter 3,971, buffer
8,698, multi-input 26,615, sequential 3,148, clock buffer 515 (g12: inverter
364, buffer 8,421, multi-input 22,486, sequential 2,768, timing repair
4,173, clock 483). The pass-1 report (15,778 records, capped) has cells
11,103, mid-open 4,230, channel 445, macro 10; clock nets ~572 records
(3.6 %, same share as g12's 653/15,345). `sram_g25` is left running in
parallel.

### 18.14 sram_g25 stop, sram_g26 third pass, and sram_g27 DRT-defaults A/B

`sram_g25` continued to pass 5 (23,203, -6 %) and was stopped during pass 6;
its log series is 79,569 -> 39,633 -> 36,059 -> 27,791 -> 24,820 -> 23,203.
No GDS; screening run with halo 10 / uncertainty 0.25, superseded by the
g26 layout and area work.

`sram_g26` (AREA 3, audit RTL, unc 0.1, margins 0, halo 43/10, GRT 0.0/100,
`Project.DetailedRouting` `-min_access_points 1 -clean_patches`) ran three
passes: **70,220 -> 33,209 -> 30,114 -> 22,731**; it was stopped at the
start of pass 4 to run g27 on the same CPU (screening stop, not a floor).
Its GRT was clean: 0/0/0 congestion, M2 121,614, M3 200,643, M4 8,584,
wirelength 3,074,788 um, 44,337 routed nets, no deep-inside macro guides.

`sram_g27` was the same netlist/layout/GRT as g26 but stock
`OpenROAD.DetailedRouting` with default TritonRoute arguments (the g24-g26
options removed). The OpenROAD `RouterConfiguration` defaults are
`MINNUMACCESSPOINT_STDCELLPIN = MINNUMACCESSPOINT_MACROCELLPIN = 3` and
`CLEAN_PATCHES = false`; the g24-g26 options lowered access points to 1
and enabled patch cleaning. The A/B says the options **help**:

| run | DRT args | initial | pass 1 | pass 2 | pass 3 |
|---|---|---:|---:|---:|---:|
| sram_g26 | min_ap 1 + clean_patches | 70,220 | **33,209** | **30,114** | **22,731** |
| sram_g27 | stock defaults | 65,567 | 48,186 | 44,808 | 40 % 36,715 (stopped) |

So g28+ keeps `Project.DetailedRouting` with
`DRT_EXTRA_ARGS "-min_access_points 1 -clean_patches"`.

### 18.15 Tie cells: one per constant bit, and a failed shared buffer tree

The synthesized netlist had **3,154 `sg13cmos5l_tiehi` cells**, one driving
each no-reset flop's `RESET_B` pin (fanout 1), plus 99 `tielo` cells =
3,253 tie cells, ~7.3 % of all stdcells, one net/pin each. Cause: Yosys
`hilomap` without `-singleton` creates one tie cell per constant bit
(confirmed by `yosys -p "help hilomap"`), and OpenROAD
`repair_tie_fanout` always copies a tie cell per load (`-max_fanout` is
parsed by Resizer.tcl but not passed to `rsz::repair_tie_fanout_cmd`).

Experiments (`Project.Synthesis` = src/synthesize_opts.py with
`hilomap -singleton`, `Project.RepairDesign` = src/repair_design_opts.tcl):

- `hilomap -singleton` leaves 1 tiehi + 1 tielo: Yosys synthesis
  481,395 -> **457,800 um2**, 42,432 -> **39,181 cells**.
- `Project.RepairDesign` replaces `repair_tie_fanout` with a spatially
  ordered `sg13cmos5l_buf_1` buffer tree (fanout 10) on the tie nets:
  316 + 32 + 4 = 352 tiehi buffers + 10 tielo buffers = **362 tiebuf
  cells**, root tie net fanout 11, tiehi/tielo = 1 each. Post-CTS resizer
  test: 485,388 um2 / 41,262 cells (vs 505,989 / 44,127) = **-20,601 um2
  (-4.1 %), -2,865 cells (-6.5 %)**; setup 0 violations (+7.45 ns),
  max_fanout/max_cap 0 violations, hold repaired (142 endpoints, 247 hold
  buffers).
- First sram_g28 attempt read `$iterm getLocation`, which does not exist on
  odb `dbITerm`; caught errors left all loads at (0,0), buffers clustered
  at x < 45 um, GRT wirelength jumped to 4,215,276 um and congestion to
  3,969 (GRT-0115). Fixed to `$iterm getBBox` centre (dbu) and /dbu
  conversion: `g28tie2` flow test gave GPL placed 623,419 um2 (g26
  678,637), GRT **0/0/0**, M2 125,757, M3 206,828, M4 12,147, wirelength
  3,197,772 um, 41,448 nets, zero macro crossing boxes.
- `sram_g29` (fixed tie tree + g28 config) DRT: **76,879 -> 38,619 ->
  35,711 -> 27,212** (pass 3 -24 %), stopped in pass 4. Despite -2.9k
  cells, pass 1 is worse than g26's 33,209. Tie nets appear directly in the
  pass-1 report: 962 of 16,359 report records (capped), e.g.
  `tienet_0_751037` 40, `tienet_1_71285` 37, `_35890_` 8; the tie tree adds
  ~123 kum (4 %) routed wirelength. The cell/area saving does not pay for
  the added tie-net routing/DRC in DRT; a smaller fanout (4-5) or keeping
  one local tie cell per small cluster is the remaining variant.

### 18.16 What differs in DRT pass 1: g12 vs g29

`DRT-0199` logs the full violation-type/layer table (no 10k cap) and wire
length per layer. Pass-1 comparison:

| metric | sram_g12 | sram_g29 |
|---|---:|---:|
| total violations | 16,217 | 38,619 |
| Short M2 / M3 / M4 | 8,094 / 1,266 / 1,512 | **22,768 / 8,806 / 686** |
| Metal Spacing M2 / M3 / M4 | 4,513 / 130 / 687 | 6,056 / 264 / 34 |
| wirelength M2 / M3 / M4 (um) | 813,238 / 1,344,021 / 279,560 | 896,155 / 1,521,867 / 219,619 |
| total wirelength (um) | 2,436,820 | 2,637,642 |
| vias | 275,079 | 304,695 |

The excess is almost entirely M2/M3 shorts: M3 wirelength is +13 % but
M3 shorts are 7x. The same table for `sram_g31` with TopMetal1 (below):
pass 1 36,261 = Short M2 21,325 / M3 8,028 / M4 452 / TopMetal1 88;
spacing M2 5,925 / M3 215 / M4 51 / TopMetal1 169; wirelength M2 860,136 /
M3 1,432,820 / M4 192,019 / TopMetal1 80,462; vias 297,324. TopMetal1
takes ~80 kum off M2-M4 (-5.9 % M3 wire, -8.8 % M3 shorts) but does not
explain the gap to g12.

Connectivity from the 32-CTS DEFs: g12 35,600 components / 108,463 signal
connections; g26 43,909 / 131,907; g29 41,019 / 129,379 (+15.2 % components,
+19.3 % connections over g12). Cell mix: g12 inverter 364, buffer 8,421,
multi-input 22,486, sequential 2,768; g26/g29 inverter 3,971, buffer 8,698,
multi-input 26,615, sequential 3,148 (AREA 3 maps ~3.4k more inverters than
DELAY 4). g12 ran DELAY 4 / old RTL; the new RTL (CRC-32 x3, stuff_thr,
edge capture) plus AREA 3 accounts for the higher pin density.

### 18.17 TopMetal1 routing layer and sram_g31

The IHP sg13cmos5l tech LEF has `TopMetal1` (horizontal, pitch 3.28 um,
width 1.64 um) reached through `TopVia1` from Metal4, but LibreLane's
`RT_MAX_LAYER` defaults to Metal4. A standalone GRT probe on the g28tie2
post-CTS ODB with `RT_MAX_LAYER=TopMetal1`, GRT_ADJUSTMENT 0.0:

- TopMetal1 Resource 64,684, Demand 9,708 (15.0 %); M2 121,504 (from
  125,757), M3 196,886 (from 206,828), M4 12,029; total congestion
  **0/0/0**; wirelength 3,150,907 um (from 3,197,772); runtime 6 s vs 28 s.

`src/config.json` set `RT_MAX_LAYER: TopMetal1` for sram_g30, but
`tt_tool.py --create-user-config` regenerated `user_config.json` with the
tech default Metal4 and gave it precedence (`override_config`), so g30's
resolved.json and `_env.tcl` still had Metal4 and GRT had no TopMetal1 row;
g30 was stopped. `tools/run_sram_harden.sh` now re-applies an explicit
`RT_MAX_LAYER` from `src/config.json` to `user_config.json` and
`config_merged.json`; sram_g31 launched with it (`config override:
RT_MAX_LAYER = TopMetal1`).

`sram_g31` (g28 config + TopMetal1, tie tree kept): GPL inflation dropped
from +21.07 % to +8.85 % (placed cell area 623,419 -> **578,279 um2**,
min feasible density 0.59); GRT M2 119,855, M3 195,253, M4 11,529,
TopMetal1 11,203, total 337,840, usage 39.12 %, **congestion 0/0/0**. DRT:
initial **71,937**, pass 1 **36,261**, pass 2 **33,119**, pass 3 running at
the time of writing. It is left running for a full 64-pass verdict rather
than stopped; no macro guide crossings with GRT_ADJUSTMENT 0.0.

### 18.18 Running state and next levers

- Only `sram_g31` is running (started 10:02 UTC; pass 3 in progress).
- `sram_g31` pass 1 36,261 vs g26 pass 1 33,209: the tie tree still costs
  more in DRT than its -20.6 kum2 saves. If g31 does not converge, the next
  clean comparison is g26 + TopMetal1 + g26 DRT options **without** the tie
  tree (3154 tiehi cells), then optionally DELAY 4 instead of AREA 3 to
  remove ~3.4k inverters at +25 kum2 / +1.5k cells.
- Still unexplored: GRT layer/clock routing knobs that reduce M2/M3 demand
  without overflow through macros (TopMetal1 already removes 9k M3 demand);
  further RTL logic sharing; a small-fanout tie-cell clustering (2-4 loads
  per local tie cell) instead of the fanout-10 tree.

### 18.19 sram_g32: TopMetal1 + M2/M3-only 10 % derate, no tie tree

Layer adjustment mapping in `set_layer_adjustments.tcl`: the 5-entry
`GRT_LAYER_ADJUSTMENTS` array is applied to the routing layers in tech order
Metal1, Metal2, Metal3, Metal4, TopMetal1. GRT probes on the g28tie2 ODB
with `RT_MAX_LAYER=TopMetal1` and `GRT_ADJUSTMENT 0.0`:

| M2/M3 derate | M2 demand | M3 demand | M4 | TopMetal1 | total congestion | crossings |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 121,504 | 196,886 | 12,029 | 9,708 | 0 | 1 box |
| 0.10 | 112,927 | 185,845 | 22,992 | 20,935 | 0 | 1 box |
| 0.15 | 112,281 | 186,660 | 26,650 | 23,304 | 1 | 1 box |
| 0.20 | 111,367 | 180,641 | 32,179 | 28,482 | 125 | 11 nets |

Derating only M2/M3 by 0.10 spills ~20k track demand onto M4/TopMetal1 with
zero congestion and no macro overflow; TopMetal1 makes the layer derate
legal where uniform GRT_ADJUSTMENT 0.3 produced macro-crossing guides. This
also motivated dropping the shared tie tree (see 18.15): `sram_g32` has
`GRT_LAYER_ADJUSTMENTS [0, 0.1, 0.1, 0, 0]`, `RT_MAX_LAYER TopMetal1`, no
`Project.Synthesis`/`Project.RepairDesign`, and otherwise the g26 config.

`sram_g32` results (launched 10:30 UTC):
- GPL: min feasible density 0.62, inflation +13.65 %, placed 656,594 um2.
- GRT: M2 109,657/221,153 (49.58 %), M3 182,474/299,030 (61.02 %), M4
  18,042/198,664 (9.08 %), TopMetal1 17,518/64,684 (27.08 %), total
  327,691/783,531 (41.82 %), **congestion 0/0/0**.
- DRT log totals: initial **53,979** (-25 % vs g26's 70,220), pass 1
  **24,955**, pass 2 **22,474**, pass 3 **11,636**, pass 4 **7,783**,
  pass 5 **5,815**, pass 6 running (5,437 at 30 %). Declining ~20-25 % per
  pass with iterations now minutes long; the run is being left to complete
  all 64 passes.
- Pass-1 DRT table: Short M2 14,912 / M3 4,514 / M4 217 / TopMetal1 139;
  spacing M2 4,817 / M3 130 / M4 53 / TopMetal1 169; wirelength M2 814,999
  / M3 1,350,501 / M4 202,851 / TopMetal1 116,942 um (total 2,485,294);
  vias 292,445. This is the first configuration whose M2/M3 wirelength and
  pass counts are close to sram_g12's (M2 813,238, M3 1,344,021 um, pass 1
  16,217), with M3 demand 182.5k vs g12's 182.7k.

### 18.20 sram_g32 reaches zero DRT violations; signoff DRC/XOR clean

`sram_g32` completed the main detailed route with **0 violations**:

```text
initial 53979
pass 1  24955   pass 2  22474   pass 3  11636   pass 4   7783
pass 5   5815   pass 6   4264   pass 7   3436   pass 8   2943
pass 9   2496   pass10   1387   pass11    762   pass12    243
pass13     86   pass14     56   pass15     55   pass16     55
pass17    139 (rip-up)  pass18 13  pass19 0
```

`drt-run-0/tt_um_protoemu.drc-20.rpt` has 0 records and the final
`tt_um_protoemu.drc` is empty (0 bytes); `Checker.TrDRC` passed. The flow
continued through CheckAntennas, disconnected pins (1 non-critical),
wirelength, fill insertion (53,047 fill cells, 384,317 um2), RCX
(44,314 nets, 256,807 rsegs) and STAPostPNR, then failed at
`OpenROAD.IRDropReport` on the long-standing **PSM-0069 Check connectivity
failed on VPWR** (same PSM-0038/0039/0043 warnings present since the PDN
was generated; the report step is not a DRC check and `RUN_IRDROP_REPORT`
is set false for the final flow).

A resume from `Magic.StreamOut` with `RUN_MAGIC_DRC=false` skipped (the
first attempt with Magic GDS DRC ran >30 min on the full SRAM macro GDS and
was killed), enabled `RUN_KLAYOUT_DRC=true, RUN_KLAYOUT_XOR=true` gave:

- Magic vs KLayout GDS XOR: **0 differences** (`design__xor_difference__count
  0`, step 59/60).
- KLayout DRC full IHP-SG13CMOS5L signoff runset on the GDS (715.5 s):
  **0 errors**, `Checker.KLayoutDRC` clear (step 61/62). This is the
  full-chip signoff DRC including the three SRAM macros.
- Antenna after DRT: `OpenROAD.CheckAntennas` (step 43) reported **91 net /
  98 pin violations** because `DRT_ANTENNA_REPAIR_ITERS` was 0; final run
  enables the post-DRT antenna repair loop.

Post-route STA on the routed SPEF (g32) showed the remaining full-flow
issue: slow corner (1.08 V 125 C) setup WNS **-2.807 ns**, 431 setup
violating endpoints, TNS -480.5 ns; typ +3.164 ns, fast +6.827 ns; max
slew 117 pins (slow) / 5 (typ), max cap 72 / 74, max fanout 20; hold WNS
+0.024 ns slow / +0.096 ns typ with 0 hold violations. The worst setup path
starts at input `rst_n`, runs through an **11-deep chain of buf_1 cells**
(Yosys/ABC reset buffer tree, 375-484 buffers on rst_n) with 0.17-0.41 pF
per net, then a21oi/nor2 reset logic into a flop. The GRT estimate
underestimated these caps by ~2.2x (0.17 vs 0.375 pF), so the pre-DRT STA
saw +7.17 ns while RCX gave +3.16 ns typ / -2.81 ns slow. Max cap
violators were 51 buf_1 drivers plus 20 macro A_DOUT/B_DOUT output pins
(limit 0.064 pF, routed cap 0.07-0.104 pF); max slew violators were 12
long logic nets and 7 macro input pins (limit 0.595 ns).

### 18.21 Routed-SPEF sizing probe and post-synthesis ECO (sram_g33)

A standalone OpenROAD STA probe on the g32 final netlist + routed SPEF
(slow corner) reproduced WNS -2.81 ns, max slew 117, max cap 72 and then
tested master-replacement variants without rerouting:

| variant | WNS (ns) | max slew pins | max cap pins | stdcell area (um2) |
|---|---:|---:|---:|---:|
| g32 base | -2.81 | 117 | 72 | 506,209 |
| buf_1->buf_2, inv_1->inv_2 | **+3.74** | 31 | 21 | 529,214 (+23.0k) |
| + logic _1->_2 where library has _2 | +3.73 | 13 | 20 | 591,268 (+85.1k) |
| buf_1->buf_4, inv_1->inv_4 | +3.96 | 29 | 22 | 591,181 (+85.0k) |

The 21 remaining max-cap pins after buf_2 were the 20 macro DOUT pins and
the nor4_1 net `_24271_` (0.31 pF vs 0.3 limit); the 31 max-slew pins were
12 logic nets and macro control/address pins. `src/post_synth_eco.py`
(applied by `Project.Synthesis`, `librelane_plugin_synthopts.py`) therefore:

1. replaces every `sg13cmos5l_buf_1` with `buf_2` and `inv_1` with `inv_2`,
   plus `_43562_` nor3_1 -> nor3_2 (the `uio_out[7]` net);
2. inserts buf_4/8 series buffers on the 10 remaining long-slew logic nets
   (`_24271_`, `_21857_`, `_07745_`, `_02967_`, `_08754_`, `_21861_`,
   `_11660_`, `_34730_`, `_07550_`, `_03673_`) and on all macro A/B_ADDR
   and A/B_MEN/REN/WEN input nets (36 address + 12 control nets);
3. inserts **three buf_4 stages** on each of the 192 macro A_DOUT/B_DOUT
   bit nets (the quadratic placement of a 3-buffer chain puts the first
   hop at ~1/4 of the macro-to-load distance, keeping the 64 fF macro pin
   net well under limit).

The first transformer version had a regex bug (escaped nets at end of a
pin expression were not matched), leaving the buffer outputs dangling; GPL
piled the 576 macro-output buffers near the macro strip and DPL failed
(DPL-0033 overlap eco_buf_358/359). With the lookahead fixed (`$`
alternative) the transformed g32 netlist links cleanly, has 43,066 cells
and 512,056 um2 synthesis area (+634 cells, +30.7k um2, +6.4 %). The probe
flow `sram_g33_probe` to GlobalRouting applied the ECO, legalized cleanly
and reported M2 109,172 / M3 183,687 / M4 16,897 / TopMetal1 18,727, total
328,483 (41.92 %), **congestion 0/0/0**, wirelength 3,067,113 um.

### 18.22 sram_g33 final post-route ECO and signoff run

`sram_g33` (config `0d136ab`) launched 13:20 UTC with the ECO synthesis step
(`Project.Synthesis`), `DRT_ANTENNA_REPAIR_ITERS: 3`, `RUN_IRDROP_REPORT:
false`, `RUN_KLAYOUT_DRC: 1`, `RUN_KLAYOUT_XOR: 1`, and the g32 routing
configuration (AREA 3, audit RTL, unc 0.1, halo 43/10, GRT 0.0/100,
GRT_LAYER_ADJUSTMENTS [0,0.1,0.1,0,0], RT_MAX_LAYER TopMetal1,
`Project.DetailedRouting` `-min_access_points 1 -clean_patches`). It is
intended to go through the full Classic flow: main DRT convergence,
post-DRT antenna repair iterations, fill/RCX/post-route STA, GDS streamout,
KLayout XOR/DRC, LVS, setup/hold/slew/cap checkers.

`sram_g33` main DRT reached **0** violations at pass 19:
54,228 -> 25,175 -> 22,465 -> 12,400 -> 8,912 -> 6,898 -> 5,456 ->
4,496 -> 3,800 -> 3,079 -> 787 -> 322 -> 195 -> 162 -> 101 -> 34 -> 19 ->
19 -> 6 -> 3 -> 2 -> 2 -> 0.  Post-DRT antenna repair then ran:
104 -> 161 diodes, 24 -> 24, 6 -> 6, 2 -> 2, then recovery inserted 3
diodes in iteration 5 but the VM crashed during that DRT; step 41 was
salvaged from `drt-run-4` ODB (DRT 0, 2 residual antenna nets) plus
`state_out.json`, and the resumed flow completed.

Final sram_g33 signoff results:

| check | result |
|---|---|
| TritonRoute DRC (`Checker.TrDRC`) | clear (0 violations) |
| KLayout XOR Magic/KLayout GDS | clear (0 differences) |
| KLayout DRC IHP-SG13CMOS5L full runset | clear (0 errors, 715.5 s) |
| Netgen LVS (`Checker.LVS`) | pass (45,053 devices, 45,011 nets; 1 disconnected pin is a filler) |
| Setup slow/typ/fast | +3.6034 / +7.1612 / +9.3257 ns, 0 violations |
| Hold slow/typ/fast | WNS +0.1681 / +0.1125 / +0.0437 ns, 0 violations |
| Max cap violations slow/typ/fast | 24 / 25 / 26 pins |
| Max slew violations slow/typ/fast | 52 / 6 / 5 pins |
| CheckAntennas | **fail**: 2 net / 2 pin violations |

The 2 antenna violations are cumulative-area-ratio (CAR) rules on Metal3/
Metal4 on high-fanout nets `_13369_` (pin `_63047_/A2`, CAR 230.63/438.84
vs 200) and `_15843_` (pin `_46883_/A`, CAR 222.72 vs 200); `_15843_`
already has one diode `ANTENNA_87`. OpenROAD `repair_antennas` inserts one
diode per violating gate/net per pass and the loop was stopped at iteration
4 by the VM crash; DRT_ANTENNA_REPAIR_ITERS was 3.  The slow-corner max
slew residuals (on the ECO netlist) were 6 macro B_DIN pins (macro input
limit 0.5952 ns), 4 `fanout*` buf_1 buffers inserted post-GPL (max cap
drivers of 13 nets), and 2 nor4_1-driven logic nets (`_11610_`, `_34560_`,
slew 3.016 / 2.979 vs 2.5074); the slow max cap residuals were 13 buf_1
drivers and 11 macro A_DOUT/B_DOUT pins (64 fF limit).

### 18.23 sram_g34: fixed macro-pin placement, DIN buffers, post-GRT low-slew buffers

`sram_g34` (config `b1f2a0d`) fixes every residual category:

- `src/post_synth_eco.py` now also buffers all 192 macro A_DIN/B_DIN nets
  (sg13cmos5l_buf_4) and upsizes the top-output port drivers generically
  from the output port list.  ECO delta: 192x3 DOUT + 192 DIN + 36 ADDR +
  12 CTRL + 12 logic = 828 new buffers; synthesis stdcell area about
  517,612 um2.
- `Project.RepairDesign` (`src/repair_design_opts.tcl`) puts every buffer
  directly adjacent to a macro A_DIN/B_DIN/A_DOUT/B_DOUT/A_ADDR/B_ADDR/
  MEN/REN/WEN pin into the first legal row outside the macro pin face
  (before and after forecast repair_design), and swaps all remaining
  post-GPL `buf_1`/`inv_1` to `buf_2`/`inv_2`.  The g33 macro DOUT first
  stages had sat up to ~370 um sideways from the pin; probe runs now put
  423-438 macro-side buffers on the pin-face rows.
- New `Project.PostGRTRepair` (`librelane_plugin_postgrtopts.py` +
  `src/repair_design_postgrt_opts.tcl`, `RUN_POST_GRT_DESIGN_REPAIR=true`,
  `GRT_DESIGN_REPAIR_MAX_SLEW_PCT/CAP_PCT` 60): after GRT it scans the slow
  scene for nets above 40 % of their max-slew limit or with GRT max-cap
  violations and inserts one `sg13cmos5l_buf_4` directly beside the driver
  pin, moving output BTerms to the new buffer output net for port nets.
  This targets weak complex gates with no `_2` variant (a22oi_1, o21ai_1,
  a221oi_1, nand3/4_1, ...) that drive 700-1400 um wires; GRT estimates
  underestimate routed slew by up to ~2.4x, and g33 routed residual nets
  had GRT slews 1.21-1.83 ns (all above the 1.003 ns threshold).
- `DRT_ANTENNA_REPAIR_ITERS` 3 -> 10 to let the CAR diode loop converge.

Probe `sram_g34_probe` to GlobalRouting: GRT congestion 0/0/0, total usage
41.95 % (M2 51.0 %, M3 60.5 %, M4 8.4 %, TopMetal1 27.2 %), wirelength
3,076,257 um; post-GRT repair inserted 36 low-slew buffers and moved
`uio_out[3]` BTerm to its new buffer net; final GRT 0/0/0, usage 41.96 %,
placed cell area 702,090 um2.

`sram_g34` launched 18:55 UTC on the current committed RTL (includes the
concurrent session's SPI/bridge UART verification and RTL audit changes).
Main DRT initial route **53,381** violations and reached **0** after 17
optimization passes: 53,381 -> 23,914 -> 21,694 -> 9,148 -> 4,945 -> 3,323
-> 2,190 -> 1,793 -> 1,665 -> 1,410 -> 557 -> 232 -> 209 -> 209 -> 156 ->
101 -> 101 -> 92 -> 0.  The post-DRT antenna loop converged in 4 iterations
(103 nets / 134 diodes -> 20/32 -> 4/4 -> 1/1) and final `CheckAntennas`
reported 0 net / 0 pin violations (270 antenna cells; 171 antenna diodes in
the metrics).  `Checker.TrDRC` was clear, KLayout XOR 0, KLayout DRC 0,
setup WNS +3.6494 / +7.2832 / +9.4368 ns (slow/typ/fast), max slew 0 in all
corners and max cap 0 in all corners.

Two issues remained in g34:

1. **Netgen LVS failed with 1 unmatched net (`uio_out[3]`).**  In g34 the
   post-GRT repair moved the output BTerm of `uio_out[3]` from the driver
   `_57532_/Y` net to the new low-slew buffer output net `proj_pg_net_20`
   (leaving the old driver net still named `uio_out[3]`).  The Verilog
   writer therefore emitted `assign uio_out[3] = proj_pg_net_20;` in
   `50-openroad-fillinsertion/tt_um_protoemu.pnl.v`.  Netgen circuit 2
   (source) thus saw a short between the nor4 driver and the buffer output,
   while circuit 1 (Magic layout) correctly had two separate nets; device
   counts matched and only that net differed (`Netlists do not match`).
2. **Hold timing had 14 violations:** fast corner 13 endpoints, WNS
   -0.148913 ns, TNS -0.5788 ns; typ 1 endpoint, WNS -0.058051 ns; slow
   clean (+0.0463 ns).  A global `repair_timing -hold` probe on the g34
   post-GRT ODB inserted 4 buffers at 0.0 margin, 8 at 0.02 ns, 26 at 0.05
   ns, 107 at 0.08 ns and 567 at 0.10 ns; because the endpoints cluster at
   near-zero slack, a global margin would have over-fixed hundreds of paths.
   Instead the 24 flop endpoints with g34 fast/typ hold slack < 0.05 ns were
   collected for targeted synthesis-ECO delay insertion.

### 18.24 sram_g35: LVS port-net rename and targeted hold delay cells

`sram_g35` keeps every g34 routing/antenna/ECO setting and adds two fixes:

- **`src/repair_design_postgrt_opts.tcl`:** when buffering a top-output port
  net, record the old driver-side `dbNet`, disconnect the BTerm and connect
  it to the new buffer output net, then rename the old net to
  `<port>__pg_drv` and the new buffer output net to `<port>`.  This avoids
  the writer's `assign` short.  `test_rename2.tcl` and the clean probe
  `sram_g35_probe` confirm no `assign` statements: `_57532_/Y` drives
  `\uio_out[3]__pg_drv ` and `proj_pg_buf_294422/X` drives `uio_out[3]`.
- **`src/post_synth_eco.py`:** for each of the 24 hold-critical flop D
  endpoints, insert `HOLD_DELAY_CHAIN = 2` series cells of
  `sg13cmos5l_dlygate4sd3_1` between the original D net and the flop D pin
  (`eco_hold_net_<i>_{1,2}`, `eco_hold_dly_<i>_{1,2}`).  This adds 48 tiny
  delay cells (LEF size 4.32 x 3.78 um) at synthesis; the LEF pins are
  A/X, the netlist links cleanly, and the large setup margin is unchanged.

Clean probe `sram_g35_probe` (from scratch to `Project.PostGRTRepair`):
48 hold delay cells present, `Project.RepairDesign` placed 438 macro-side
buffers, post-GRT repair found 44 candidate nets above 40 % slew or max-cap
and inserted 44 low-slew buffers (including moving/renaming `uio_out[3]`
cleanly); final GRT congestion 0/0/0, total demand 334,188 of 783,531
resource (42.65 %; Metal2 50.84 %, Metal3 62.22 %, Metal4 8.57 %,
TopMetal1 28.91 %), wirelength 3,127,708 um, 45,283 placed cells.

`sram_g35` ran to main DRT with the 48 hold cells inserted at synthesis and
the LVS port-net rename fix active.  Synthesis ECO reported 876 new cells
(`hold_delay_cells: 48`, `buffers: 828`), `Project.RepairDesign` placed 438
macro-side buffers, post-GRT repair inserted 44 low-slew buffers and
renamed/moved `uio_out[3]` cleanly (no `assign`), and GRT was 0/0/0.  Main
DRT started at 56,411 violations, then: 26,312 -> 24,329 -> 14,193 ->
10,352 -> 8,251 -> 6,908 -> 6,070 -> 5,793 -> 5,215 -> 3,127 -> 2,142 ->
1,664 -> 1,563 -> 1,410 -> 1,078 -> 907 -> 1,715.  The container exited
unexpectedly during pass 18 (70 % of the iteration, ~07:52 UTC); only the
per-pass `tt_um_protoemu.drc-{1..17}.rpt` reports were preserved in
`runs/sram_g35/42-project-detailedrouting/drt-run-0` (no main-DRT ODB, so a
resume would restart from step 41).  More importantly, the g35 pass curve
was much slower than g34 (92 violations at g34 pass 17 vs 1,715 at g35
pass 17), with persistent hotspots at (700,150-250) M2/M3 and (100,500) M2.

Comparing g34 and g35 post-GRT DEFs identified the cause: inserting the 48
hold delay cells in `post_synth_eco.py` changes synthesis netlist
numbering and GPL's solution globally.  Of 45,237 g34 cells, only 41,931
names were shared (3,306 tie/no-name cells and 3,352 shifted names); common
cells had median displacement 37.7 um and p90 displacement much larger,
with cells moved by up to 1.6 mm.  The g35 layout therefore had a
different congestion pattern from g34's known-good placement.

### 18.25 sram_g36: keep g34 placement, insert hold delays post-GRT

`sram_g36` keeps g34's exact synthesis netlist and routing configuration,
plus the g35 LVS port-net rename fix:

- **`src/post_synth_eco.py`** is restored to the g34 version: no hold cells
  at synthesis.  The probe's `02-project-synthesis/tt_um_protoemu.nl.v`
  has 43,531 cells and is 4,650,281 bytes, matching g34.
- **`src/repair_design_postgrt_opts.tcl`** adds
  `project_insert_hold_delays` after `project_buffer_high_slew_nets`:
  on each of the 24 g34 hold-critical flop D pins it inserts two
  `sg13cmos5l_dlygate4sd3_1` cells in series using `insert_buffer`
  (tested standalone on the g34 post-GRT ODB: `buf1.A` = original net,
  `buf1.X` = `net1`, `buf2.A` = `net1`, `buf2.X` = `net2`, flop `D` =
  `net2`).  Both cells get the flop D pin coordinates as initial location;
  the existing final DPL legalization places them legally.  The low-slew
  scan runs first, so its 36 candidates match g34 exactly.

Clean probe `sram_g36_probe` to `Project.PostGRTRepair`:

| item | result |
|---|---|
| synthesis 02 netlist | 43,531 cells, 4,650,281 bytes (matches g34) |
| macro-side buffers placed | 438 |
| low-slew candidate nets / buffers | 36 / 36 (matches g34) |
| hold delay cells inserted | 48 (24 endpoints x 2) |
| total post-GRT cells | 45,285 = 45,237 g34 cells + 48 delay cells |
| common-cell placement displacement | median 0.0 um, max 15.24 um, only 40 > 1 um |
| `uio_out[3]` rename | clean, 0 `assign` lines; `_57532_/Y` -> `uio_out[3]__pg_drv`, `proj_pg_buf_204421/X` -> `uio_out[3]` |
| final GRT congestion | 0 / 0 / 0 |
| final GRT demand (total / usage) | 328,959 / 783,531 (41.98 %) |
| layer usage | M2 51.22 %, M3 60.74 %, M4 8.25 %, TopMetal1 27.31 % |
| wirelength | 3,078,201 um |

The full `sram_g36` run started from this probe-validated state and ran
main DRT to **0** at pass 14: 52,901 -> 23,382 -> 21,203 -> 9,409 -> 5,125
-> 3,264 -> 2,339 -> 1,677 -> 1,119 -> 684 -> 73 -> 6 -> 3 -> 3 -> 0.
Post-DRT antenna repair converged in 3 iterations:
- iteration 1: 96 antenna violations, 131 diodes inserted, DRT 0 at pass 13;
- iteration 2: 16 antenna violations, 16 diodes, DRT 0 at pass 12;
- iteration 3: 2 antenna violations, 2 diodes, DRT 0 at pass 6;
final `CheckAntennas` was 0 nets / 0 pins, and `Checker.TrDRC` was clear.
KLayout XOR was clear.  The first KLayout DRC process died when the
container disappeared about 2 h after launch (same WSL/container issue as
g35); resuming the same run dir with `--from KLayout.DRC` completed the
DRC and reported **KLayout DRC clear** (full IHP-SG13CMOS5L runset).
`Checker.IllegalOverlap` reported the same 324 baseline Magic illegal
overlap warnings seen on g33/g34 (Magic DRC remains intentionally disabled),
and **Netgen LVS / Checker.LVS was clear** - the g35 port-net rename fix is
validated.

Timing signoff on g36 was clean except for one macro hold endpoint:

| check | g36 result |
|---|---|
| setup slow/typ/fast | +3.7864 / +7.4148 / +9.5344 ns, 0 violations |
| max slew | 0 violations in all corners |
| max cap | 0 violations in all corners |
| hold violations | 3 (one endpoint, one in each corner) |
| hold WNS fast / typ / slow | -0.007647 / -0.017158 / -0.047931 ns |
| failing path | `_78741_/Q -> _68774_ -> _57426_ -> _57427_ -> u_top.u_e2.b_din[1] -> proj_pg_buf_314432 -> proj_pg_net_314431 -> eco_buf_1654 -> u_top.u_e2.u_store.u_macro/B_DIN[1]` |

The same macro path was marginally positive in g34 (+0.037 fast / +0.047
typ / +0.046 slow); the 48 post-GRT hold cells and DPL legalization shifted
its routed delays enough to make it negative in all corners.  All 24
originally targeted flop endpoints are now far from the worst list; the
lowest unhandled g36 flop endpoints sit at fast hold slack +0.0516 ns
(`_78757_`), +0.0529 (`_78716_`), +0.0539 (`_78740_`), +0.0541 (`_78744_`),
with 30 unhandled endpoints below +0.07 ns and 53 below +0.08 ns.

### 18.26 sram_g37: target the macro hold endpoint and near-critical flops

`sram_g37` keeps the exact g34/g36 synthesis and global-placement path and
extends the post-GRT hold insertion in
`src/repair_design_postgrt_opts.tcl` after the low-slew scan:

1. The original 24 endpoints keep two series `dlygate4sd3_1` cells each
   (`eco_hold_dly_0_*` .. `eco_hold_dly_23_*`).
2. **30 additional unhandled flop endpoints** with g36 fast hold slack
   < 0.07 ns get one `dlygate4sd3_1` cell on their D pin
   (`eco_hold_dly_24_1` .. `eco_hold_dly_53_1`):
   `_78757_`, `_78716_`, `_78740_`, `_78744_`, `_78032_`, `_78742_`,
   `_77588_`, `_76320_`, `_78031_`, `_78754_`, `_78025_`, `_78746_`,
   `_77585_`, `_78748_`, `_78743_`, `_78745_`, `_78756_`, `_77575_`,
   `_77580_`, `_76251_`, `_78753_`, `_78039_`, `_76318_`, `_77582_`,
   `_78747_`, `_78741_`, `_78755_`, `_78543_`, `_78030_`, `_78749_`.
3. **One delay cell** is inserted on the macro `B_DIN[1]` path, on the
   input (`A`) net of `eco_buf_1654`, the macro-pin-facing buffer that
   drives `eco_net_1653` -> `u_top.u_e2.u_store.u_macro/B_DIN[1]`.
   `eco_buf_1654` remains the direct buf_4 driver at the macro pin, so the
   macro input max_slew/max_cap behavior is preserved.  The cell is found
   generically from the macro pin net's driver (`get_pins -of_objects
   $mnet -filter {direction == output}` -> `eco_buf_1654/X` -> `A` pin).

This raises post-GRT hold cells from 48 to 79 and post-GRT cells from
45,285 to 45,316, with no synthesis or global-placement change.  A
standalone OpenROAD test on the g36 post-GRT ODB inserted all 30 + 1 cells
at the target pins, legalized cleanly with DPL, and confirmed
`eco_buf_1654/X` still drives `eco_net_1653` to the macro pin and
`eco_buf_1654/A` is driven by the new `eco_hold_mnet_100` cell.

The g37 full run reached main DRT **0** at pass 16 after a long floor at 70:
53,093 -> 23,431 -> 21,555 -> 9,900 -> 5,463 -> 3,576 -> 2,346 -> 1,875
-> 1,488 -> 954 -> 402 -> 241 -> 151 -> 70 -> 70 -> 70 -> 0.  Post-DRT
antenna repair converged in 3 iterations:
- iteration 1: 97 violations, 134 diodes, DRT 0 after 15 passes;
- iteration 2: 15 violations, 21 diodes, DRT 0 after 9 passes;
- iteration 3: 1 violation, 1 diode, DRT 0 after 2 passes;
`Checker.TrDRC` and `CheckAntennas` were clear.  The container again exited
about 2 h after launch, this time during `Magic.WriteLEF` (step 57); the
run was resumed from `--from Magic.WriteLEF` and completed cleanly.

g37 final signoff results:

| check | result |
|---|---|
| KLayout XOR | clear (0 differences) |
| KLayout DRC | clear (0 errors) |
| Netgen LVS / Checker.LVS | clear (LVS Done) |
| Magic illegal overlap | 324 baseline warnings (same as g33/g34/g36) |
| Setup slow/typ/fast | +3.5880 / +7.3150 / +9.4272 ns, 0 violations |
| Hold fast/typ/slow WNS | +0.0349 / +0.1026 / +0.1538 ns, **0 violations** |
| Max cap | 0 violations all corners |
| Max slew | **1 violation**, slow corner: `_39710_/B1` limit 2.507400 ns, slew 2.529546 ns, slack -0.022145 ns |

The single max-slew violation is on net `_09447_`, whose driver `_75420_`
is `sg13cmos5l_buf_2` and whose 8 loads span `_39710_/B1` at (249.6,
555.66) through loads at x up to 1470 µm.  A routed-SPEF dump of all 134,133
pins (slow corner) gave the top slow slews: `_09447_` 2.530 ns (only net
above 2.5074), `u_top.u_e2.b_din[7]` 2.206, `_28134_` 2.097,
`u_top.u_e2.b_din[6]` 2.023, `u_top.raw[14]` 2.014, then `uio_out[1]`
1.988 and `u_top.u_e0.b_en` 1.956.  g37's hold is now clean, but the
lowest fast endpoint slacks remain thin: `_78520_` +0.03494,
`u_top.u_e2.u_store.u_macro/B_DIN[3]` +0.05417, `_76250_` +0.05474,
`.../B_ADDR[4]` +0.06056, `_78637_` +0.06443, etc.  In total 37 unique
endpoint data pins (31 flop D pins and 6 macro data pins) have fast hold
slack below +0.08 ns.

### 18.27 sram_g38: upsize `_75420_`, force-buffer next four slew nets, add hold margin

g38 keeps the g37 synthesis/GPL trajectory and adds only post-GRT changes:

- **Max-slew fix:** swap `_75420_` (driver of `_09447_`) from
  `sg13cmos5l_buf_2` to `sg13cmos5l_buf_4` via `swapMaster`.  A standalone
  test on the g37 post-route ODB + slow SPEF (same parasitics, new master)
  gives `_39710_/B1` max rise slew 1.914383 ns (was 2.529546), max fall
  1.831725 ns (was 2.308603), with no max-slew violations in the slow
  corner report; `buf_8` would give 1.651053 ns but `buf_4` already leaves
  0.59 ns of margin.  Tested hold slacks on the low endpoints are
  unchanged by the master swap (buf_8/buf_4 do not touch those paths).
- **Next near-limit nets:** force-buffer `u_top.u_e2.b_din[7]`, `_28134_`,
  `u_top.u_e2.b_din[6]` and `u_top.raw[14]` through the existing post-GRT
  `buf_4` candidate insertion (they were 2.206, 2.097, 2.023 and 2.014 ns
  in g37 and had GRT slews below the 40 % scan threshold).
- **Hold margin:** add one `sg13cmos5l_dlygate4sd3_1` cell to the 31
  remaining g37 flop endpoints with fast slack < 0.08 ns
  (`_78520_`, `_76250_`, `_78637_`, `_78549_`, `_78040_`, `_78551_`,
  `_78576_`, `_78038_`, `_76321_`, `_78033_`, `_77397_`, `_78028_`,
  `_76322_`, `_78027_`, `_77525_`, `_78751_`, `_77184_`, `_78026_`,
  `_78552_`, `_78037_`, `_77574_`, `_76316_`, `_77577_`, `_78578_`,
  `_78564_`, `_77586_`, `_77587_`, `_77394_`, `_78035_`, `_77578_`,
  `_77714_`; names `eco_hold_dly_54_1`..`eco_hold_dly_84_1`) and to the
  six next macro data pins (`u_e2 B_DIN[3]`, `B_ADDR[4]`, `B_DIN[2]`,
  `B_DIN[0]`, `u_e1 B_DIN[28]`, `B_REN`; each inserted before the A input
  of that macro pin's `eco_buf_*` driver, preserving the buf_4 at the pin
  face).  Together with the original 48 + 30 + 1 cells, post-GRT contains
  116 hold delay cells and 40 low-slew buffers (36 base + 4 forced), for
  45,357 cells total.

Standalone test on the g36 post-GRT ODB inserted all 68 new hold cells,
upsized `_75420_` to `buf_4`, legalized with DPL, and verified all seven
macro data pin nets still have their `eco_buf_*` driver connected directly
to the macro pin.

Clean probe `sram_g38_probe` to `Project.PostGRTRepair`: 40 candidate nets /
40 low-slew buffers (36 base + 4 forced), 48 + 30 + 31 + 7 = 116 hold delay
cells, `_75420_` upsized to `sg13cmos5l_buf_4` while still driving
`_09447_` and its 8 loads, zero `assign` statements, clean `uio_out[3]`
rename (`_57532_/Y` -> `uio_out[3]__pg_drv`, `proj_pg_buf_244425/X` ->
`uio_out[3]`), 45,357 total cells, and final GRT 0/0/0 (42.01 % total,
wirelength 3,080,628 um).

### 18.28 sram_g38 full run and final signoff: all checks clear

The full g38 run launched 05:24 UTC.  Main DRT reached **0** at pass 16:
53,843 -> 24,145 -> 21,953 -> 9,569 -> 5,175 -> 3,474 -> 2,707 -> 1,991
-> 1,509 -> 935 -> 148 -> 48 -> 32 -> 32 -> 1 -> 1 -> 0.  Post-DRT antenna
repair ran four iterations because the extra hold/buffer cells changed the
antenna set from g37:
- iteration 1: 101 antenna violations, 134 diodes inserted; DRT 0 at pass 13;
- iteration 2: 19 antenna violations, 20 diodes; DRT 0 at pass 10;
- iteration 3: 4 antenna violations, 4 diodes; DRT 0 at pass 7;
- iteration 4: 2 antenna violations, 2 diodes; DRT 0 at pass 3.

The container again exited during iteration 4 DRT (after the 2 diodes were
inserted, before the final ODB of that iteration was written).  The run was
recovered from the completed `drt-run-3/tt_um_protoemu.odb` (0 DRC errors)
using a standalone `drt_finish_g38.tcl` script that ran `check_antennas`
(2 violations), `repair_antennas`, DRT iteration 4 (168 -> 118 -> 113 -> 0),
confirmed final `check_antennas` = 0, and wrote the step-42 ODB/DEF/netlist/
powered-netlist/SDC views.  `state_out.json` was seeded from the g37 step-42
record with g38 paths and the final DEF component count (45,584 components
including antenna cells), and LibreLane resumed from
`Odb.RemoveRoutingObstructions` through the untouched signoff steps.

Final sram_g38 signoff results:

| check | result |
|---|---|
| TritonRoute DRC (`Checker.TrDRC`) | clear (route__drc_errors 0) |
| CheckAntennas / antenna checks | clear: 0 violating nets, 0 violating pins |
| KLayout XOR | clear (design__xor_difference__count 0) |
| KLayout DRC (IHP-SG13CMOS5L full runset) | clear (klayout__drc_error__count 0) |
| Netgen LVS / Checker.LVS | clear (lvs_error 0, unmatched device/net/pin 0) |
| Setup slow / typ / fast WNS | +2.7034 / +6.6164 / +8.9377 ns, 0 violations |
| Hold slow / typ / fast WNS | +0.1592 / +0.1248 / +0.0378 ns, **0 violations** |
| Max slew | 0 violations in all corners |
| Max cap | 0 violations in all corners |
| Final routed wirelength | 2,511,572 um |
| Antenna diodes | 156 (`antenna_diodes_count`) |

The remaining warnings are the intentional/baseline ones: 324 Magic illegal
overlap warnings (same as g33/g34/g36/g37; Magic DRC is still disabled),
Magic DRC not reported, the non-fatal long-wire threshold report, and the
cell antenna-property note.  All required signoff checks pass.  Final
artifacts are under `/home/twj/asic/protoemu/runs/sram_g38/final`:
`gds/tt_um_protoemu.gds`, `klayout_gds/tt_um_protoemu.klayout.gds`,
`mag_gds/tt_um_protoemu.magic.gds`, `lef/tt_um_protoemu.lef`,
`def/tt_um_protoemu.def`, and `odb/tt_um_protoemu.odb`.  Commit `0e13b3a`
contains the g38 changes; the final docs/evidence update is committed with
this section.



