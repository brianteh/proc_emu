# Looking at the layout: viewer, screenshots, and what exists when

> 2026-12-14. Written after using this to see the SRAM harden mid-flight. Three
> tools, in order of usefulness: the violation map (`tools/drt_map.py`, see
> `docs/DRT_CONVERGENCE.md` §11), the OpenROAD **web viewer**, and headless
> screenshots of it through `agent-browser`.
>
> Related: `docs/DRT_CONVERGENCE.md` (what the maps showed), `tools/keep_awake.ps1`
> (long runs), `docs/SRAM_VARIANT.md` (the configuration being looked at).

## 1. What exists on disk, and when

| stage | artifact | shows |
|---|---|---|
| after `OpenROAD.GlobalRouting` | `<step>/tt_um_protoemu.odb` | placement, PDN, global-route guides |
| `OpenROAD.DetailedRouting` in flight | **nothing** — the router works in memory (`DRT_SAVE_SNAPSHOTS = False`) | — |
| DRT finished | routed DEF/ODB in the DRT step dir, then the flow streams out | real wiring |
| `DRT_SAVE_SNAPSHOTS = 1` | one DEF per iteration | the route growing pass by pass |

So a live DRT cannot be watched through a file that does not exist yet. The
honest options are the last completed ODB (placement + guides), or turning
snapshots on for the *next* DRT start.

KLayout is not an option for a DEF: it has no DEF reader, and the image ships
KLayout 0.30.13 (`klayout`) and Magic (`magic`) but they need a GDS/LEF, which
only exists after streamout.

## 2. Start the web viewer on any ODB

The image's OpenROAD has `-web` (see `openroad -help`): a browser viewer, no X
server, no X forwarding.

```bash
ODB=/home/twj/asic/protoemu/runs/sram_g8/36-openroad-globalrouting/tt_um_protoemu.odb
podman rm -f orweb >/dev/null 2>&1
podman run -d --name orweb --network host -v "$HOME:$HOME" \
  ghcr.io/librelane/librelane:3.1.0.dev8 \
  openroad -no_splash -web -db "$ODB"
podman logs orweb 2>&1 | grep -i -e web -e http    # -> http://localhost:39209
```

Notes that matter:

- `--network host` puts the server on WSL's loopback; **WSL2 localhost
  forwarding makes that URL reachable from the Windows browser**, verified with
  `Invoke-WebRequest` returning 200. Without `--network host` you would have to
  publish the port.
- The port is auto-assigned and printed in the log (`[INFO WEB-0001] Server
  started on http://localhost:<port>`), so read it rather than assuming.
- `[WARNING WEB-0003] Could not launch default browser` is harmless — there is
  no browser in the image.
- The viewer loads the ODB **once**, at container start; to look at a newer
  artifact, restart the container with the new `-db`.

### In the viewer

- wheel zooms at the cursor, drag pans, the left panel toggles layers,
  clicking a shape fills the Inspector (net / instance / layer).
- the Tcl console runs database commands, but the web viewer is **non-GUI
  mode**: view commands are refused —
  `[INFO GUI-0001] Command zoom_to is not usable in non-GUI mode`.
- hide layers to read it: uncheck `Cont`, `Via1`, `Metal2`, `Via2`, `Metal3`,
  `Via3`, `TopVia1` to leave `Metal1` (the cell area) plus `Metal4` (the power
  grid). That is the picture where the two PDN densities are obvious: straps
  every **8.84 µm** over the SRAM band, every **50 µm** over the standard cells.

## 3. Screenshots without a desktop (`agent-browser`)

The viewer is a web page, so a headless Chrome can open it, click its controls
and save PNGs. That is how the images below were taken; nothing needs WSLg.

```bash
# one session per task; the name is stable for the worktree
agent-browser session id --scope worktree --prefix drt          # -> drt-xxxxxxxxxxxx

S=drt-xxxxxxxxxxxx
agent-browser --session $S open http://localhost:39209
agent-browser --session $S wait 8000                            # canvas + WebGL warm-up
agent-browser --session $S snapshot -i                          # refs for the layer checkboxes
agent-browser --session $S click '@e22'                         # quote @refs (see below)
agent-browser --session $S mouse move 300 300                   # aim at the macro band
agent-browser --session $S mouse wheel -700                     # negative = zoom in
agent-browser --session $S screenshot "C:\Users\USER\AppData\Local\Temp\opencode\drt\viewer-zoom2.png"
agent-browser --session $S close
```

Gotchas, all hit for real:

| gotcha | what happens | fix |
|---|---|---|
| `@eN` unquoted from PowerShell | PowerShell treats a leading `@` as splatting, the CLI prints its usage | quote it: `click '@e22'` |
| `agent-browser viewport 1900 1000` | `Unknown command: viewport` in 0.43.0 — the help line belongs to another subcommand | screenshots come out at the headless window size (1272×638 by default); zoom instead |
| layer checkboxes | the snapshot shows them as generic `checkbox "Visible"` with no layer name | refs follow the panel order: `e22` Cont, `e24` Metal1, `e26` Via1, `e28` Metal2, `e30` Via2, `e32` Metal3, `e34` Via3, `e36` Metal4, `e38` TopVia1, `e40` TopMetal1 (each row is a Visible/Selectable pair) |
| `gui::zoom_to` in the console | `not usable in non-GUI mode` | zoom with `mouse wheel` after `mouse move`, or `Fit` (`@e74`) |
| stale picture | the viewer holds the ODB it opened with | restart the container |

### The frames captured from `runs/sram_g8`

| file (`%TEMP%\opencode\drt\`) | view |
|---|---|
| `viewer.png` | whole die, all layers |
| `viewer-m4.png` | Metal1 + Metal4 only: the power grid without clutter |
| `viewer-zoom1.png` | macro band, ≈×10 |
| `viewer-zoom2.png` | ≈×25 into one macro row and the standard-cell rows above it |

What they show: the three SRAM macros occupy the **left 42 %** of the die
(x ≈ 20–723 µm, y ≈ 20–275 µm) as three long rows; everything right of
x ≈ 723 µm is standard cells only; and on that one layer the power grid runs at
two densities, 8.84 µm inside the macro band and 50 µm everywhere else. That is
the visual counterpart of the violation map: the dense region is where the
macro also obstructs Metal1 and Metal3, so it is the only place where the
router has nothing but the Metal4 gutters to work in.

## 4. Frames captured in this repository

Kept under `docs/images/` so they travel with the documents:

| file | view | taken from |
|---|---|---|
| `g9-layout-all-layers.png` | whole die, all layers | `runs/sram_g9`, post-global-routing ODB |
| `g9-layout-m4.png` | Metal1 + Metal4 only: the cell area and the power grid | same |
| `g9-layout-macroband.png` | ≈×10 into the macro band, showing the three rows and the empty corridors between them | same |
| `pass-15.png` | every detailed-route violation at pass 15 as a dot, over the macro footprints and the 104 Metal4 straps | `tools/drt_map.py runs/sram_g9` |
| `pass-15-crop.png` | the same, cropped to the macro band (x 0–760, y 0–460 µm) | `tools/drt_map.py runs/sram_g9 --crop 0 0 760 460` |

The viewer they came from is a container on the lane's loopback; the exact recipe
is §2 above and the screenshots are §3's `agent-browser` sequence. Reproduce a
frame with:

```bash
ODB=$(ls ~/asic/protoemu/runs/<tag>/*openroad-globalrouting/tt_um_protoemu.odb | tail -1)
podman run -d --name orweb --network host -v "$HOME:$HOME" \
  ghcr.io/librelane/librelane:3.1.0.dev8 openroad -no_splash -web -db "$ODB"
podman logs orweb | grep http      # -> the URL to open in the browser
```

What these particular frames show: three macro rows in the left 42 % of the die
at 8.84 µm power-stripe pitch, the 85 µm corridors between them free of both
cells and stripes, and the standard-cell area to the right and above with the
50 µm stripe pitch — the two PDN regimes on one layer, and the corridors that the
pass-15 violation map is almost entirely sitting in.

## 5. What still needs a GDS

For the actual wiring, wait for DRT to finish (or turn on
`DRT_SAVE_SNAPSHOTS`), then:

```bash
podman run --rm -e DISPLAY=:0 -v /tmp/.X11-unix:/tmp/.X11-unix \
  -v "$HOME:$HOME" ghcr.io/librelane/librelane:3.1.0.dev8 \
  klayout /path/to/design.gds
```

WSLg is available on this machine (`/tmp/.X11-unix/X0` exists), so that window
lands on the Windows desktop; a KLayout installed natively on Windows works
just as well on a copied GDS. The GDS itself comes from the flow's streamout
(`KLayout.StreamOut`/`Magic.StreamOut` after DRT) — or from a streamout run
against the routed DEF if the DRC check aborts the flow.
