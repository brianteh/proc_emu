# Week-4 Progress — ASIC harden of record (no FPGA board)

> 2026-12-12. There is no FPGA board yet, so Week 4 takes the ASIC path:
> put the verified three-engine top behind the Tiny Tapeout wrapper, target
> 60 MHz on the 8×4 tile, run the harden of record, gate-level simulation
> and the local precheck. The bench witnesses are deferred until hardware
> arrives; nothing here depends on them.

## Decision revised with measurements: flop store vs SRAM

Week 1 chose the IHP `RM_IHPSG13_1P_256x32` SRAM macro per engine because
the flop store was estimated at 9,819 cells/engine and the tile budget was
assumed to be ~32 K cells. Week 4 measured the actual 8×4 core from the
Week-1 harden (`runs/wokwi_smoke_w1/final/metrics.json`):

| Quantity | Value |
|---|---|
| Die | 1724.16 × 710.64 µm = 1,225,262 µm² |
| Core | 1,208,170 µm² |
| Three-engine top with flop stores | 819,194 µm² = **67.8% of core** |
| Three-engine top core-only (SRAM path) | ~275,000 µm² |

The flop store therefore **does fit** the 8×4 core at ~68% utilization,
contrary to the Week-1 estimate. It also preserves the verified packet
chaining, whose successor prefetch reads `prog[pc+1]` combinationally; a
synchronous SRAM would force a fetch pipeline and a chain-prefetch
redesign. **The harden of record uses the flop arm.** The SRAM arm remains
the area-margin option if placement/timing fails, and the F27 note in
`docs/W3_PROGRESS.md` records what it would require.

## What landed

- `src/project.v` is now the real `tt_um_protoemu` wrapper around `pe_top`
  (three engines, host SPI register file/loader, host FIFOs, 4×4 bridge,
  pin resolver).
- `info.yaml`: top module `tt_um_protoemu`, 8×4 tiles, 60 MHz, all five
  RTL sources.
- `src/config.json`: `CLOCK_PERIOD` 16.667 ns, `PL_TARGET_DENSITY_PCT` 70.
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

## Harden of record (running)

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

## Deferred (no board)

- FPGA bench witnesses for the zero-host SPI↔UART bridge and the chained
  USB packet.
- Board-level pin-class/pull-up checks.
