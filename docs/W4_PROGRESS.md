# Week-4 Progress — ASIC harden of record (no FPGA board)

> 2026-12-12. There is no FPGA board yet, so Week 4 takes the ASIC path:
> put the verified three-engine top behind the Tiny Tapeout wrapper, target
> 60 MHz on the 8×4 tile, run the harden of record, gate-level simulation
> and the local precheck. The bench witnesses are deferred until hardware
> arrives; nothing here depends on them.

## Decision revised with measurements: flop store vs SRAM

Week 1 chose the IHP `RM_IHPSG13_1P_256x32` SRAM macro per engine because
the flop store was estimated at 9,819 cells/engine. Week 4 first tried the
flop arm on the strength of the yosys probe (819,194 µm² = 68% of the
1,208,170 µm² core), but the **TT flow synthesis is 50% larger**:

| Measurement | Area | vs 1,208,170 µm² core |
|---|---|---|
| yosys probe, 64-word flop top | 819,194 µm² | 67.8% |
| TT-flow synthesis, 64-word flop top | **1,226,966 µm²** | **101.556%** |
| TT-flow synthesis, 40-word flop top | **984,226 µm²** | **81.46%** |
| Estimate, 36-word flop top | ~943,800 µm² | ~78.1% |
| Estimate, SRAM core + 3 macros | ~500,000 µm² | ~41% |

The 64-word harden failed at Stage 28 (Global Placement, `GPL-0301`):
the standard cells are 18,796 µm² larger than the core. **64 words cannot
fit the 8×4 tile.** The 40-word retry synthesises at 984,226 µm² (81.46%)
but the placer leaves one instance unplaced (`GRT-0010`) at every target
(80/82/85), i.e. it is at the free-area/congestion limit. The current retry
uses a **36-word flop store** (~78.1%): every actual program is ≤35 words
(I²C is the largest at 35), so the three-engine architecture, packet
chaining, and verified RTL are preserved. The top loader writes the actual
`.bin` word count (the `.hex` pads I²C to 48). The SRAM arm remains the
fallback if 36 words still fails placement/routing; F27 in
`docs/W3_PROGRESS.md` records the fetch/chain redesign it would need.

## What landed

- `src/project.v` is now the real `tt_um_protoemu` wrapper around `pe_top`
  (three engines, host SPI register file/loader, host FIFOs, 4×4 bridge,
  pin resolver).
- `info.yaml`: top module `tt_um_protoemu`, 8×4 tiles, 60 MHz, all five
  RTL sources.
- `src/config.json`: `CLOCK_PERIOD` 16.667 ns, `PL_TARGET_DENSITY_PCT` 80.
- `run_harden.sh`: regenerates `src/user_config.json`, then hardens through
  the cached `ghcr.io/librelane/librelane:3.1.0.dev8` Docker image (the
  local venv lacks `pyosys`, so the non-Docker path stops at
  `Yosys.JsonHeader`).
- `run_rtl_test.sh`: runs the real top suite (`verif/top`), not the old
  smoke test.
- `run_gl_test.sh`: copies the hardened
  `runs/wokwi/final/nl/tt_um_protoemu.nl.v` into `verif/top` and runs the
  top suite against the CMOS5L cell models (`GATES=yes`).
- `run_precheck.sh`: derives the top GDS name from `--print-top-module`.
- `verif/top/Makefile`: RTL/GL switch (`GATES=yes`) and the wrapper in the
  RTL source list.
- `sync_wsl.sh`: preserves the generated `src/user_config.json` and
  `src/config_merged.json` across `--delete`.

## Harden of record — 36-word retry

The harden is the LibreLane classic flow at 60 MHz on the 8×4 tile:
synthesis → floorplan/macro placement (none) → placement → CTS → routing →
RCX/STA → Magic/KLayout streamout → DRC/LVS. Results, including the
critical-path report and final metrics, are recorded here when the run
completes:

| Gate | Result |
|---|---|
| Synthesis/area | TBD |
| Setup/hold at 16.667 ns | TBD |
| Detailed routing / DRC | TBD |
| LVS | TBD |
| GDS | TBD |

## Gate-level and precheck (after the harden)

1. `bash run_gl_test.sh` — the same five top tests (SPI ID/register,
   loader+UART TX, HOST_TX→UART bridge, UART RX→HOST_RX, zero-host
   SPI↔UART loopback) on the hardened netlist.
2. `bash run_precheck.sh` — Tiny Tapeout submission packaging + the full
   KLayout DRC/precheck (~83 min for the DRC).
3. Record the reports and the gate-level result in this document.

## What the process found (continuing the numbering)

- **F32 — a combinational latch in the bridge passed both simulators.**
  `pe_top.bridge.dsel` was assigned only inside the route `if` branches.
  `verif/top` runs Verilator with `-Wno-fatal`, so the warning did not
  stop a green suite; LibreLane's lint stage treated it as an error and
  stopped the harden at step 3. Fixed with an explicit `dsel = 3'd0`
  default. **Criticality: HIGH for signoff** — this is the class of
  defect a simulator-only flow misses and the harden gate exists to catch.
- **F33 — the generated user config was deleted by the sync.**
  `src/user_config.json` is produced by `tt_tool --create-user-config` in
  WSL, but `sync_wsl.sh --delete` removed it because it is not in the
  canonical D: tree. The first harden died before LibreLane. Fixed by
  excluding `src/user_config.json` and `src/config_merged.json` from sync
  and by regenerating the user config inside `run_harden.sh`.
  **Criticality: MEDIUM process** — otherwise the harden is not
  reproducible from a clean sync.
- **F34 — the local LibreLane venv lacks pyosys.**
  `--no-docker` reaches `Yosys.JsonHeader`, which needs the Yosys Python
  bindings; the venv has only `yowasp_yosys`, and the OSS CAD Suite Yosys
  0.71 has no `-y`. The supported path is the cached LibreLane Docker
  image. **Criticality: MEDIUM environment** — recorded so the flow is
  run with Docker, not silently downgraded.
- **F35 — the yosys probe under-counted the flow area by 50%.**
  The standalone probe mapped the 64-word top at 819,194 µm² (68% of
  core), but the TT flow's synthesis produced 1,226,966 µm² (101.556%)
  and global placement failed with `GPL-0301`. The probe is fine for
  relative deltas, not for fit decisions. **Criticality: HIGH for
  signoff** — the harden, not the probe, decides whether the design
  fits. The response is a smaller flop store (36 words, ~78%) and, if
  that still fails, the SRAM arm.
- **F37 — the 40-word store is at the placer's free-area limit.**
  With 40 words the flow synthesizes 984,226 µm² (81.46% of core) but
  leaves one instance unplaced (`GRT-0010`) at targets 80, 82 and 85;
  at 80 it also warns `GPL-0302`. This is placement/congestion, not a
  >100% area failure. The next retry is 36 words (~78.1%), still above
  the 35-word I²C program. **Criticality: HIGH flow-fit** — the usable
  flop capacity of this tile is ~36 words, not 64.
- **F36 — `.hex` padding vs the store depth.** The assembler pads the
  `$readmemh` image to a 16-word boundary, so the 35-word I²C program
  becomes 48 words; a 36-word store loaded from `.hex` would write out
  of range. The top loader now reads the `.bin` actual word count. The
  engine unit bench keeps the padded `.hex` because its store is 64
  words. **Criticality: MEDIUM tooling** — the host loader contract is
  "actual words", not "padded image".

## Deferred (no board)

- FPGA bench witnesses for the zero-host SPI↔UART bridge and the chained
  USB packet.
- Board-level pin-class/pull-up checks.
