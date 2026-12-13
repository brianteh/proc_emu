# Week-4 Progress — ASIC harden of record (no FPGA board)

> **Configuration:** this record is the *2-engine flop* harden (712,741 µm² =
> 58.99 %, WNS +1.2463 ns). The tree also carries the *3-engine SRAM* variant
> (`SRAM_VARIANT.md`). See `docs/INDEX.md` before quoting a number.

> 2026-12-12. There is no FPGA board yet, so Week 4 takes the ASIC path:
> put the verified top behind the Tiny Tapeout wrapper, target 60 MHz on
> the 8×4 tile, run the harden of record, gate-level simulation and the
> local precheck. The bench witnesses are deferred until hardware
> arrives; nothing here depends on them.
>
> **Supported envelope of the current 2-engine / 64-word flop / FIFO-8
> configuration:** see `docs/LIMITATIONS.md`.

## Status snapshot — 2026-12-12 19:15 (harden in progress)

**Design of record:** 2 engine slices, 64 × 32-bit flop program stores,
8-byte engine/host FIFOs, host SPI + 4-entry byte bridge, 60 MHz target,
8×4 IHP tile. Engine 2 is tied off (`docs/LIMITATIONS.md`).

| Item | State |
|---|---|
| RTL freeze | done; top suite **5/5 on Icarus and Verilator** |
| Synthesis | **712,741 µm² = 58.99%** of the 1,208,170 µm² core |
| Global placement / CTS | pass |
| Detailed routing | **0 violations** (converged from 43k) |
| RCX / post-PnR STA | pass: setup WNS **+1.2463 ns** (nom_slow_1p08V_125C), hold WNS **+0.0494 ns** (nom_fast_1p32V_m40C), 0 setup/0 hold violations |
| GDS streamout (Magic/KLayout) | complete; IR drop 0.02% |
| Magic DRC (flow step) | **skipped** — not an IHP sign-off gate (F44) |
| Magic SPICE extraction / Netgen LVS | **LVS passed** (0 device/net/pin differences) |
| Antenna | **0 violating nets/pins** |
| Final views (`runs/wokwi/final`) | written: GDS 45.5 MB, DEF, LEF, SPEF, SDF, SPICE, metrics |
| Sign-off DRC (KLayout SG13CMOS5L) | **PASS** — precheck ✅, 0 DRC items, deck runtime 61 min |
| Precheck (`run_precheck.sh`) | **PASS** — 10/10 checks (DRC, zero-area, pins, boundary, layers, cell names, analog pins, Verilog) |
| Gate-level sim (`run_gl_test.sh`) | **PASS 5/5** on the hardened netlist |
| Push of W4 commits to `mine` | done in this session |

Two failures earlier in the day were environmental, not design:

1. The Docker Desktop VM disappeared twice (`unexpected EOF`) because the
   host entered standby about every 30 minutes and the two WSL VMs
   overcommitted 15.7 GB of RAM (F42).
2. The resumed DRC ran sky130 tools on the IHP layout for over an hour
   because `--pdk` was placed before `--dockerized`, which LibreLane does
   not forward into the container (F41).

Both are fixed (standby/hibernate off, `.wslconfig` memory cap, resource
saver off, PDK flag after `--dockerized`), and the harden can now be
resumed from stage 62 in about a minute with `HARDEN_RESUME=1` (F43)
instead of repeating PnR.

**To check progress without logs:** confirm the Magic process is still
consuming CPU, not just idle:

```bash
C=$(docker ps -q | head -1)
docker top $C -o pid,time,pcpu   # TIME must grow; 0 %CPU with frozen TIME is a hang
```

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
| Estimate, 40-word + FIFO 8 | ~877,000 µm² | ~72.6% |
| TT-flow synthesis, 2-engine 64-word + FIFO 8 | **712,741 µm²** | **58.99%** |
| Estimate, SRAM core + 3 macros (3 engines) | ~500,000 µm² | ~41% |

The 64-word three-engine harden failed at Stage 28 (Global Placement,
`GPL-0301`): 1,226,966 µm² vs 1,208,170 µm² core. **64 words at three
engines cannot fit.** The 40-word three-engine store (984,226 µm², 81.46%)
leaves one instance unplaced (`GRT-0010`) at targets 80/82/85. A 40-word +
FIFO-8 variant (72.6%) and a 36-word store (78.1%) both pass global
placement and CTS but fail post-CTS detailed placement (`DPL-0033`, 271 and
422 violations). The three-engine flop path is exhausted at this tile/clock.

The current retry keeps the **full 64-word store** but instantiates **two
engines** and FIFO depth 8: one engine's area (~1/3 of the top) pays for
the larger stores, landing at roughly 58% of core. This preserves the
64-word ISA and all current programs, at the cost of one engine slice; the
third engine is the SRAM-arm future, not the flop harden. The top loader
writes the actual `.bin` word count (the `.hex` pads I²C to 48).

## What landed

- `src/project.v` is now the real `tt_um_protoemu` wrapper around `pe_top`
  (three engines, host SPI register file/loader, host FIFOs, 4×4 bridge,
  pin resolver).
- `info.yaml`: top module `tt_um_protoemu`, 8×4 tiles, 60 MHz, two engine
  slices (64-word stores, FIFO 8), all five RTL sources.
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

## Harden of record — 2-engine 64-word retry

The harden is the LibreLane classic flow at 60 MHz on the 8×4 tile:
synthesis → floorplan/macro placement (none) → placement → CTS → routing →
RCX/STA → Magic/KLayout streamout → DRC/LVS. Results, including the
critical-path report and final metrics, are recorded here when the run
completes:

| Gate | Result |
|---|---|
| Synthesis/area | 712,741 µm², 58.99% of core |
| Global placement / CTS | pass |
| Setup/hold at 16.667 ns | pass: WNS **+1.2463 ns** (nom_slow_1p08V_125C), hold **+0.0494 ns** (nom_fast_1p32V_m40C), 0 violations at every corner |
| Detailed routing | **0 DRC violations** after convergence (43k → 0) |
| Antenna | 0 violating nets, 0 violating pins |
| LVS (Netgen) | **passed**: 0 device / 0 net / 0 property / 0 unmatched differences, 51,372 devices each side |
| GDS | `runs/wokwi/final/gds/tt_um_protoemu.gds`, 45.5 MB |
| Sign-off DRC | KLayout SG13CMOS5L via precheck — see F44 |
| Precheck | **passed 10/10**: KLayout SG13CMOS5L DRC (0 items), pin-label overlap, zero-area (0), pin, boundary, layer, cell-name, analog-pin, Verilog syntax |
| Post-route utilisation | 68.07% of core (822,404 µm² std cells + 385,769 µm² fill) |
| Power | 28.8 mW total; IR drop worst 0.275 mV (0.02%) |
| Warnings carried | 175 max-slew and 198 max-cap checker warnings; no setup/hold violations |

The flow reported `DRC N/A` because both in-flow DRC steps were disabled:
`RUN_KLAYOUT_DRC: 0` is the TT default and Magic DRC was skipped as a
non-sign-off gate. The DRC verdict therefore comes from the precheck, not
from LibreLane.

## Gate-level and precheck (after the harden)

1. `bash run_gl_test.sh` — the same five top tests (SPI ID/register,
   loader+UART TX, HOST_TX→UART bridge, UART RX→HOST_RX, zero-host
   SPI↔UART loopback) on the hardened netlist. **Passed 5/5.**
2. `bash run_precheck.sh` — Tiny Tapeout submission packaging + the full
   KLayout DRC/precheck. **Passed 10/10**; the DRC deck itself ran 61 min.
3. Record the reports and the gate-level result in this document.
4. Post-layout SDF simulation is **not** run: see F48. `run_pls_test.sh`
   exists as optional plumbing but no test has completed, and it adds
   nothing over STA for this design.

Note that `run_gl_test.sh` simulates the post-PnR netlist with the PDK's
functional cell models and **no SDF**, i.e. zero-delay gate-level
simulation. It proves the hardened netlist is functionally identical to
RTL; it does not prove timing. Timing is the three-corner STA above.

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
  fits. The response is a 40-word store with FIFO depth 8 (~72.6%) and,
  if that still fails, a 36-word store or the SRAM arm.
- **F37 — the flop top is at the 8×4 placement/congestion limit.**
  The 40-word top (984,226 µm², 81.46%) leaves one instance unplaced
  (`GRT-0010`) at targets 80, 82 and 85; at 80 it also warns `GPL-0302`.
  The 36-word store (943,800 µm², 78.1%) passes global placement and CTS
  but fails post-CTS detailed placement (`DPL-0033`) with 271 violations
  and 134 overlaps; the clock has 6,428 fanout. **Criticality: HIGH
  flow-fit** — the 8×4 flop top needs a real area cut, not just a
  different density target.
- **F38 — FIFO depth is the effective area lever.** Reducing the engine
  and host FIFOs from 16 to 8 removes 1,024 flops (~107k µm²), bringing
  the 40-word top to ~72.6%. The demos need at most three bytes buffered
  (the SPI↔UART bridge), so depth 8 is sufficient; the engine unit tests
  keep depth 16. **Criticality: MEDIUM architecture** — the W1 "depth 16
  confirmed" decision is traded for ASIC fit; 8 is recorded as the
  harden value.
- **F36 — `.hex` padding vs the store depth.** The assembler pads the
  `$readmemh` image to a 16-word boundary, so the 35-word I²C program
  becomes 48 words; a 40-word store loaded from `.hex` would write out
  of range. The top loader now reads the `.bin` actual word count. The
  engine unit bench keeps the padded `.hex` because its store is 64
  words. **Criticality: MEDIUM tooling** — the host loader contract is
  "actual words", not "padded image".

- **F39 — the 3-engine flop top cannot close on 8×4.** Every store/density
  combination tested (64/40/36 words, FIFO 16/8, targets 70–85) either
  exceeds the core, leaves an instance unplaced, or fails post-CTS
  detailed placement. The harden compromise is **2 engines + 64 words +
  FIFO 8** (~58% estimate), which keeps the ISA capacity and all programs
  and drops one slice. Restoring the third engine requires the SRAM arm.
  **Criticality: HIGH architecture** — the Week-1 3-engine decision is
  superseded for the flop harden of record. The full supported envelope
  and future-protocol limits are in `docs/LIMITATIONS.md`.
- **F40 — the 2-engine harden container died in detailed routing.**
  The 2-engine/64-word/FIFO-8 top passes global placement and CTS at
  **712,741 µm² = 58.99%** of core. Eleven minutes into detailed routing
  Docker returned `error waiting for container: unexpected EOF`; the
  router was still at 43k violations (1st optimization, down to 30k after
  5 min). Docker has 7.6 GiB/12 CPUs and the peak was ~3 GB, so this is
  not a classic OOM; the container was restarted externally. A rerun is in
  progress. **Criticality: OPEN** — the 43k initial DRT violations are the
  remaining routing risk; if they do not converge, the 2-engine 40-word/
  FIFO-8 variant (~45.7%) is the next density step.
- **F40 resolution — the DRT run converged, the container died for another
  reason.** The rerun drove detailed routing from 43k violations to **0**
  and completed RCX, post-PnR STA (setup +1.2463 ns, hold +0.0494 ns, zero
  violations) and GDS streamout. The `unexpected EOF` was not a router
  limit; it was the Docker Desktop VM disappearing (F42). Routing is
  therefore no longer an open risk at 58.99%.
- **F41 — `--dockerized` silently dropped `--pdk`, so the DRC gate ran
  sky130 tools on the IHP layout.** LibreLane forwards to the container
  only the arguments that follow `--dockerized`
  (`__main__.py: argv = sys.argv[index("--dockerized") + 1:]`). The resume
  command passed `--pdk-root ... --pdk ihp-sg13cmos5l` *before*
  `--dockerized`, so the container run fell back to the sky130A default:
  its `resolved.json` listed sky130 paths, `TECH_LEF` was
  `sky130_fd_sc_hd__nom.tlef`, and Magic read the IHP GDS with the sky130
  deck ("Cell sg13cmos5l_buf_1 couldn't be read", 70+ minutes of CPU, and
  then a meaningless `COUNT: 0`). `tt_tool`'s own `--harden` command is
  correct because it places `--pdk` after `--dockerized`. The fix is
  argument order, verified by a containerized probe resolving
  `STD_CELL_LIBRARY: sg13cmos5l_stdcell`. **Criticality: HIGH
  reproducibility** — every "DRC hung" observation before this point was
  this bug, not design size; the resume path in `run_harden.sh` now keeps
  the PDK flag after `--dockerized` and explains why.
- **F42 — the Docker Desktop VM disappears mid-run; host standby and WSL
  memory overcommit.** Two runs died with `error waiting for container:
  unexpected EOF` (14:26 during DRT, 18:15 during Magic DRC). The Windows
  event log shows the host entering sleep roughly every 30 minutes
  (Kernel-Power 42/107 at 13:02, 13:32, 14:14, 16:14, 16:44, 17:27,
  17:57), the VM's `init.log` stops at the same instant as the EOF, and
  the host has 15.7 GB total with a 7.6 GB Docker VM plus a 7.8 GB kali
  VM. Fixes: `powercfg /change standby-timeout-ac 0` (and hibernate),
  `/mnt/c/Users/USER/.wslconfig` capping the general WSL VMs at 4 GB, and
  disabling Docker Desktop's resource saver, which was logged doing
  `fstrim` + `drop_caches` immediately before a VM stop.
  **Criticality: HIGH environment** — nothing in the design caused the
  EOFs, and `docker top` showing `TIME` climbing is the reliable way to
  tell a working step from a dead one.
- **F43 — resuming a harden needs a second entry point.** `tt_tool.py
  --harden` runs `shutil.rmtree("runs/wokwi")` and passes
  `--force-run-dir`, so an interrupted run could not be continued and
  every retry repaid the full ~1.5 h PnR. `run_harden.sh` now supports
  `HARDEN_RESUME=1` (with `HARDEN_FROM`, default `Magic.DRC`): it
  regenerates the user config, removes the one incomplete step directory,
  and calls LibreLane directly, which loads each finished step from its
  `state_out.json` and restarts at Magic DRC in ~1 minute. The resume
  guard checks for a finished step, not for `resolved.json`, because that
  file is rewritten on every start. **Criticality: MEDIUM process** —
  resume turned a 4-hour retry loop into a 1-minute restart while the
  DRC/LVS issues were being fixed.
- **F44 — for IHP, the sign-off DRC is KLayout, not Magic.** The TT
  precheck gates each check by technology
  (`tt/precheck/precheck.py`): `Magic DRC` runs only for `sky130A`, while
  `ihp-sg13cmos5l` gets `KLayout SG13CMOS5L DRC` — the PDK's own deck,
  `…/ihp-sg13cmos5l/libs.tech/klayout/tech/drc/ihp-sg13cmos5l.drc` —
  plus the pin-label, boundary, power-pin, layer, zero-area and Verilog
  checks. The competition FAQ says the same: "the precheck and shuttle
  sign-off use KLayout DRC, not Magic". LVS is **not** in the precheck; it
  is the flow's `Netgen.LVS` + `Checker.LVS`. Consequence: the ~1 h Magic
  DRC pass at stage 62 was not a sign-off gate, so the harden was resumed
  at `Magic.SpiceExtraction` and finished in 2.5 min with LVS passed. The
  `RUN_KLAYOUT_DRC: 0` in `src/config.json` is the TT default ("save some
  time"); the KLayout pass happens in the precheck. **Criticality: HIGH
  signoff-mapping** — the gate that matters for IHP is
  `run_precheck.sh`, and it must not be confused with the flow's Magic
  DRC.
- **F45 — the Docker Desktop VM died a third time, at the end of Magic
  DRC.** At 19:52:30 the CLI reported `unexpected EOF` with the container
  listed as `Up` one second earlier. Host free RAM had fallen to 3.3 GB
  during the flat DRC (15.7 GB host, 7.6 GB Docker VM, 4 GB kali VM) and
  recovered to 7.3 GB once the VMs were released. Skipping Magic DRC
  removes the heaviest step; the remaining levers are closing
  memory-heavy Windows apps and watching `docker stats` during a run.
  **Criticality: MEDIUM environment** — three EOFs in one day, all on the
  same step class, none reproduced by the design.
- **F46 — a resumed harden must recreate `pdk.json` and
  `commit_id.json`.** `tt_tool --harden` writes both after LibreLane
  returns, and `create-tt-submission` copies `runs/wokwi/pdk.json`, so the
  first precheck after a resumed run failed with
  `FileNotFoundError: runs/wokwi/pdk.json`. `run_harden.sh`'s resume path
  now rebuilds them from `resolved.json` with tt-support-tools'
  `write_pdk_json` (`PDK ihp-sg13cmos5l`, source `IHP-Open-PDK`, version
  `e73adb4…`). **Criticality: MEDIUM tooling** — the harden is only
  packageable when those side files exist.
- **F47 — the precheck passed on the first run with the correct PDK.**
  `run_precheck.sh` packed `tt_submission/tt_um_protoemu.{gds,lef,v}` and
  all ten checks came back green: KLayout SG13CMOS5L DRC with **0 items**
  (deck runtime 3656.72 s ≈ 61 min, single-threaded, 4.42 M polygons over
  1,225,257 µm²), zero-area (0), pin-label overlap, pin, boundary, layer,
  cell-name, analog-pin and Verilog syntax. The DRC report
  (`tt/precheck/reports/drc_sg13cmos5l.xml`) has an empty item list.
  Together with Netgen LVS (0 differences) and gate-level simulation
  (5/5), that closes the Week-4 gates the competition asks for: "a clean
  run through the Tiny Tapeout flow and precheck", plus the recommended
  gate-level sim. **Criticality: SIGN-OFF CLOSED.**
- **F48 — post-layout SDF simulation is descoped, deliberately.** The
  competition asks for a clean flow + precheck and recommends gate-level
  sim; neither needs SDF. STA already covers every path at three corners
  (setup +1.2463 / +6.9079 / +9.6142 ns, hold +0.6221 / +0.2902 /
  +0.0494 ns, zero violations), and this design has one clock, one
  asynchronous reset and synchronised CDC, so the classic SDF-sim
  targets (unconstrained async paths, generated clocks, false/multicycle
  paths you do not trust) do not apply. The cost was measured before
  descoping: `-gspecify` builds an 118 MB `sim.vvp` for the 51 k-cell
  netlist, and one 16.7 µs test (register ID) had not finished after 18
  minutes, SDF annotation of the 25 MB slow-corner file dominating. An SDF
  run would also only cover the vectors it executes, so it cannot
  strengthen a sign-off that STA makes exhaustively.
  `run_pls_test.sh` stays in the tree as optional plumbing (waves off,
  corner selectable) and is explicitly labelled as not-evidence.
  **Criticality: DESIGN DECISION, recorded** — GLS is the netlist proof,
  STA is the timing proof, precheck is the DRC proof.
- **F49 — the FPGA pin data in `fpga_board/7010` is the wrong board.** That
  folder is A7-Lite material (`A7_lite.xdc`, `A7_LITE_GPIO.xlsx`), whose
  GPIO1 sits on banks 15/16 and uses `AA1`/`W21`; the actual board is a
  **MicroPhase Z7-Lite (XC7Z010-1CLG400C)**, whose
  [reference manual](https://fpga-docs.microphase.cn/projects/documentation-of-microphase-fpga-board/en/latest/DEV_BOARD/Z7-LITE/Z7-Lite_Reference_Manual.html) gives
  `PL_CLK_50M = N18`, `PL_LED1 = P15`, `PL_LED2 = U12` (both active low),
  `PL_KEY1 = P16` and the JP1/JP2 tables on banks 34/35. The first build
  failed exactly as that mismatch predicts: `'AA1' is not a valid site or
  package pin name`, then `Place 30-574` (the A7-Lite clock ball `J19` is
  not clock-capable on the 7010). All 28 Z7-Lite pins now used were checked
  with `get_package_pins` on `xc7z010clg400-1` (all general-purpose; `N18`
  clock-capable). Response: real Z7-Lite XDCs and `fpga/z7010_pins.csv`, a
  3-pin self-test build (`N18`/`P15`/`U12`) that drives the design's host
  SPI on-chip and lights LED2 when ID, `IN_MAP` and `BIT_PERIOD` all match,
  and a 24-pin header map on JP1. Measured on the 7010: **3,512 LUTs
  (19.95 %)**, **1,715 FFs (4.87 %)**, 0 BRAM, **WNS +8.945 ns** and
  **WHS +0.023 ns** at 50 MHz, bitstream written — the program stores
  infer as distributed RAM, so the flop count drops from 5,931 to 1,715
  and the board is nowhere near full. **Criticality: MEDIUM bench** —
  sign-off is unaffected; the FPGA is a witness, not a gate.
- **F50 — the header build's timing miss was an over-tight output delay.**
  The first 24-pin build failed by −0.098 ns on `om1_a_reg[3] → uo_out[4]`.
  The timing report made the cause explicit: 9.654 ns of logic+route, a
  5.000 ns output budget, and **−5.409 ns of clock-path skew** (N18 → IBUF
  1.49 ns → BUFG 0.10 ns → 1.74 ns on a 1927-load tree), i.e.
  9.556 ns available against 9.654 ns needed. An output port cannot recover
  the clock-tree insertion delay. The honest constraints for these slow
  asynchronous lines are inputs **false-pathed** (3-flop/2-flop
  synchronisers inside) and outputs **2 ns** (trace + far-end setup at
  ≤6 MHz); with those, WNS is **+1.276 ns** and WHS +0.033 ns. Final fit:
  **3,431 LUTs (19.49 %), 1,589 FFs (4.51 %), 27 IOB**, 300 LUTs of
  distributed RAM, 0 BRAM. The self-test (3-pin) build closes at
  **+8.945 ns** with 3,512 LUTs / 1,715 FFs. **Criticality: MEDIUM bench** —
  the margin looks small only because the pins legitimately consume it.
- **F51 — cross-engine translation works, but the bridge applies
  buffer-then-drop, not wire backpressure.** Routing `A.RX → B.TX`
  (`ROUTE0 = 0x81`) and `B.RX → A.TX` (`ROUTE1 = 0x80`, `BRIDGE_EN = 0x03`)
  converts protocol A into B and B into A simultaneously: different
  sources, different destinations. The catch is flow control: `dst_ok()`
  gates on the destination TX FIFO having room, so a slower consumer makes
  the bridge stop moving bytes — it does **not** slow the incoming wire.
  The source RX FIFO fills (8 bytes) and the next received byte sets
  `sticky_rxovr` and is dropped; in the other direction the consumer's line
  idles between bytes. Also: a TX FIFO can never be read by the bridge
  (only its own transmitter drains it), the shipped `uart_tx`/`uart_rx`
  programs are unidirectional, and engine 2 is dead. **Criticality: DESIGN
  BEHAVIOUR, recorded** — protocol-pair translation needs matched rates, ≤8
  byte bursts, or an explicit ready/XOFF vpin handshake in the programs.
- **F52 — FIFO depth is burst tolerance, not throughput.** Depth 8 is
  0.70 ms at 115200 and 64 µs at 1 Mbit/s; 16/32 scale linearly. The
  sustained limit is `min(producer, consumer)`, so a deeper FIFO only
  delays the overflow. Measured ASIC cost of 16→8 was ~1,024 flops
  ≈ 107k µm², which is why the harden of record runs depth 8 (58.99 %);
  depth 16 would be ~68 % and 32 ~77 % of core. On the FPGA depth is nearly
  free (the entire design uses 300 LUTs of LUTRAM), so a bench-only depth
  32 parameter is the right place to spend it. **Criticality: ARCHITECTURE
  TRADE-OFF, recorded** — depth does not replace flow control.
- **F53 — a sustained byte-rate mismatch loses bytes regardless of FIFO
  depth.** The deciding quantity is bytes per second: UART 115200 8N1 is
  11.5 kB/s (86.8 µs/byte) while SPI at 1 MHz is 125 kB/s (8 µs/byte), so a
  1 MHz SPI engine feeding a 115200 UART is ~11× too fast, fills the 8-byte
  FIFO in ~64 µs and then drops ~90 % of the bytes; matching the UART needs
  SCLK ≈ 92 kHz or program-level pacing. A mismatch does not break the link,
  it shortens the stream: with a CRC or length check the transfer fails,
  without one it looks like plausible garbage, and the faster-consumer
  direction just idles the line. Depth only helps bursts and host/USB
  jitter. The order of remedies is flow control (ready/XOFF vpin) →
  program pacing → ≤depth chunking → depth. `sticky_rxovr` is the hard
  signal for a drop; a direct host TX push into a full host FIFO is dropped
  with no flag at all. **Criticality: PROTOCOL INTEGRATION, recorded** —
  rate matching or a handshake is a program requirement, not an RTL one.
- **F54 — the intended UART(A) → SPI(B) translation works with the shipped
  programs, one way, and needs no flow control.** Wiring is
  `ROUTE0 = 0x81` (E0.RX → E1.TX) + `BRIDGE_EN = 0x01`, with `uart_rx` on
  engine 0 and `spi_master` on engine 1 (6 instructions: `POP_TX`,
  `SHIFT_IO`, `PUSH_RX`, CS on the AUX slot). One SPI frame is emitted per
  UART byte, byte-transparent. No flow control is needed *in this
  direction* because the consumer runs ~90× faster (11.5 kB/s UART vs
  ~1 MB/s SPI at `BIT_PERIOD = 6`), so E1's TX FIFO stays empty and
  `POP_TX` waits; CS is deasserted between frames, which is legal. The two
  real constraints: **device B must be the SPI slave** (the shipped program
  is an SPI master; an `spi_slave` program did not exist at the time of
  this finding — it now does, `programs/spi_slave.asm`, see F73; the
  sequencer still limits a slave to a few MHz), and the **reverse direction**
  (`ROUTE1 = 0x80`) needs a duplex `uart` program plus flow control because
  SPI outruns UART ~90×. Engine 2 is not involved. **Criticality: USAGE
  GUIDANCE, recorded.**
- **F55 — Stage-0 flow control passes its co-sim gate.**
  `programs/spi_master_paced.asm` implements producer pacing
  (`WAIT_COND ., 0, RX_NOT_FULL` before each transaction), assembles in
  7 words, and is part of the `w1_build.sh` set. Its engine-level test
  fills the 16-deep bench RX FIFO, offers a 17th byte, and proves there is
  no 17th transaction and no `sticky_rxovr` — with RTL and golden agreeing
  on every drive bit, FIFO count, PC, state, ISR/OSR, CRC and flag. The
  full alternatives ladder (stage 0 program control, stage 1 depth
  parameter + sticky host-TX overrun, stage 2 FIFO 16 ≈ 68 %, stage 3 SRAM
  ≈ 41 % with the F27 fetch redesign, stage 4 third-engine shim) is in
  `docs/FLOW_CONTROL_STAGES.md`. **Criticality: TOOLING/DESIGN OPTIONS,
  recorded.**
- **F56 — the "golden divergence" at the FIFO boundary was a bench
  clocking bug.** The engine bench had two clocks (the tb `always #5`
  generator and a cocotb `Clock` started by every test) and sampled with
  `await ReadOnly()`, which on Icarus can fire a whole timestep late. One
  loop iteration then spanned 20 ns instead of 10 (`t=7675 → t=7695`), so
  the RTL advanced an extra clock while the golden model did not, and the
  two drifted apart exactly one cycle at the shift exit. The bench now has
  one clock driver and the harness advances on absolute `Timer`s parked
  1 ps after each edge; a missed edge is impossible. `golden.py` was not
  changed. Suite: 10/10 green (`uart_tx`, `uart_rx`, `spi_master`,
  `spi_master_paced`, `i2c_master`, 5 USB). **Criticality: TESTBENCH
  CORRECTNESS, fixed.**
- **F57–F61 — made-up protocol suite.** Four invented protocols (S5
  synchronous 5-bit MSB-first, A82 asynchronous 8N2, E5 externally clocked
  at a mismatched rate) are co-simulated cycle-exact against `golden.py`
  with no model change, and six translation paths run through the real
  bridge. Engine suite 25/25 (four flow-matrix, two ready-line, two
  stock-protocol, one SPI-slave), top suite 15/15 (sync→async, async→sync
  including a rate-mismatched pair, async→async, and sync→sync at a
  mismatched rate). The five findings (ISR has no clear; the bit-banged
  receiver needs `BIT_PERIOD` ≈ 16; the bridge drops under a sustained
  6→16 mismatch; translation must be bridge/host mediated; the reference
  model generalises) are in `docs/MADEUP_PROTOCOLS.md`; the RTL helpers are
  catalogued in `docs/ASSISTIVE_PRIMITIVES.md`. **Criticality: VERIFICATION
  COVERAGE AND USAGE GUIDANCE, recorded.**
- **F62 — the original mismatch test was measuring three things at once.**
  It pushed all N words into the source's host TX FIFO before starting it
  (silent drop, F53; the top FIFO is 8 deep), and the sink's `PUSH_RX` also
  overflowed its unused RX FIFO. The "8 of 40" figure was withdrawn. The
  corrected test feeds the source from `TX_STATUS`, uses a transmit-only S5
  sink and observes the source's own flags.
  **Criticality: MEASUREMENT CORRECTNESS, fixed.**
- **F63 — pacing converts drops into stalls, measured.** Engine-level,
  golden-exact: `madeup_sync5_gen` (free-running `SHIFT_IN 5` + `PUSH_RX`
  at 6 cycles/bit) into a consumer that drains every 120 cycles. Unpaced,
  the 16-deep RX FIFO fills and sets `sticky_rxovr`; with
  `WAIT_COND ., 0, RX_NOT_FULL` in front of the frame the flag stays clear
  for the whole run and the program resumes on every pop. With the consumer
  keeping up (drain every 20), both variants run clean. Four-point matrix in
  `docs/FLOW_CONTROL_STAGES.md`.
  **Criticality: FLOW-CONTROL MECHANISM, verified.**
- **F64 — the chip-top bridge froze after one destination-FIFO fill
  (FIXED).** Delivering engine 0 RX to engine 1 TX, the bridge stopped after
  exactly 12 frames with the source RX full, the sink TX empty, `br_en = 1`,
  `route0 = 0x81` and every pop condition true, but `b_rx_pop0 = 0`: the
  combinational bridge block was not re-evaluated when the destination
  `tx_count` changed, because that count was read only inside the `dst_ok`
  function (Icarus does not add function-body signals to `@*`). Fix:
  `dst_ok` now takes the four counts and the three host-push flags as
  **arguments**, so the block's dependency on them is explicit and portable;
  the logic is unchanged. Evidence: the old stall point was 12 frames; the
  new regression `test_bridge_keeps_moving_past_first_fill` delivers **110**
  frames in one run and the top suite is 11/11. Because `pe_top.v` changed,
  the harden of record is stale — the change is function-inlining-only and
  should be netlist-identical, but area/timing/LVS/precheck must be re-run
  before quoting silicon numbers. **Criticality: RTL/TOOLING, fixed and
  pending re-harden.**
- **F65 — one route holds 16 bytes, and that is the whole mismatch budget.**
  In-flight = source RX (8) + destination TX (8) (`pe_top.v:62`, `:150`,
  `:167`); the bridge has no register, it pops and pushes in the same cycle
  (`pe_top.v:507-514`, `484-495`). A stalled consumer lets a burst split
  across both FIFOs, so the 17th byte is the first loss. `POP_TX` removes a
  byte at its first bit, so the OSR byte adds no capacity. The loss is the
  source's `PUSH_RX` (`sticky_rxovr`), because the bridge refuses to pop
  when `dst_ok` is false — which is exactly the flag `RX_NOT_FULL` pacing
  watches. Bench caveat: `tb_engine` uses depth 16 (D = 32), `tb_top`/ASIC
  8 (D = 16); a shared destination shares its 8.
  **Criticality: ARCHITECTURE, recorded.**
- **F66 — the mismatch ceiling is structural: rate becomes time or loss.**
  Loss-free iff `produced − consumed ≤ 16`. The best current-design
  operating point is producer pacing: any ratio, lossless, throughput = the
  slow side, latency ≤ 16 consumer byte times. Unpaced tolerance is 16
  bytes of burst/jitter and no sustained excess; matching the byte rate
  (`T_B/T_A = bits_A/bits_B`, e.g. SCLK ≈ 92.16 kHz for UART 115200 ↔ SPI)
  is the only zero-latency answer; a host bridge can buffer arbitrarily at
  the cost of the host link. Eight conditions for a trouble-free translation
  (byte framing, the invariant, a stallable producer, a consumable sink, no
  silent upstream drop, deadlines covering `D × T_consumer`, one clock
  domain, CRC downgrade) are in `docs/FLOW_CONTROL_STAGES.md`.
  **Criticality: USAGE CONTRACT, recorded.**
- **F67 — the reference project solves the same problem differently.**
  The vendored reference is one engine with five EDF-scheduled lanes and
  **no on-chip translation**; the host is the byte path (its PIT does
  learn→spec→emulate across two chips). It answers rate mismatch with
  *report, never stall*: four 2-deep queues (`TXD = 2`, `TXN = 4`), sticky
  TX-full, per-lane underrun that sends a zero byte, sticky RX-drop, and a
  host that paces from the status frame. What it does bound is time
  (non-preemptive EDF + response-time analysis). Our bridge is the
  capability it lacks; its host-visible flags are the capability we lack.
  Full comparison in `docs/FLOW_CONTROL_STAGES.md`.
  **Criticality: ARCHITECTURE COMPARISON, recorded.**
- **F68 — pacing is only legal where the peer tolerates gaps.** The paced
  producer converts a rate mismatch into a longer inter-frame gap (CS high
  for a sync link). That is fine for any CS-framed protocol and for an
  idling UART, but unusable where the far end needs an uninterrupted clock
  or a continuous bit stream (a fixed-SCLK multi-byte burst, a serial link
  with no framing, or a response timeout shorter than the stall). Those
  need a ready/stretch line the producer reads with `WAIT_COND`, or matched
  rates by construction. Recorded in `docs/LIMITATIONS.md` under
  "Caveat on pacing". **Criticality: USAGE CONSTRAINT, recorded.**
- **F69 — the ready line is implemented as the second flow-control
  mechanism (no RTL).** `madeup_sync5_tx_rdy.asm` drives `AUX` high before
  the stalling `POP_TX` and low on the instruction that claims the byte —
  the ordering is mandatory, because the program is parked inside `POP_TX`
  and cannot change a pin afterwards. `madeup_sync5_gen_rdy.asm` waits on
  its third input slot before each frame; the COND name follows the input
  slot, so a pin mapped through `AIN` is `AUX_IN_1`. A ready bit is
  stop-and-wait (one byte in flight), so its throughput is the round trip,
  but it needs no bridge visibility and keeps the FIFOs empty; RX pacing
  keeps 16 in flight and needs no pin. Verified cycle-exact
  (`test_madeup_sync5_tx_rdy_handshake`,
  `test_madeup_sync5_gen_rdy_waits`) and end to end across two engines
  (`test_translate_ready_line_handshake`, 88 words). Engine suite 24/24,
  top suite 14/14. Also closes the "shared-vpin ready line" ladder row.
  **Criticality: FLOW-CONTROL MECHANISM, verified.**
- **F70 — both variants verified on the stock UART and SPI framings.**
  `uart_tx_rdy.asm` still decodes as 8N1 (stock decoder) with READY on
  AUX; `spi_master_rdy.asm` still produces mode-0 frames (stock
  `SpiResponder`) and generates no clock while READY is low; through the
  bridge, a paced stock-SPI producer delivers 8/8 bytes into a stock UART
  8N1 transmitter and a ready-line pair delivers 4/4, both decoded by the
  unchanged UART decoder. I2C is **not** flow-control-tested: the stock
  `i2c_master.asm` is one-shot and halts, so it has no sustained stream to
  pace; the recipe (gate between STOP and START, or use `cd_stretch` for a
  mid-frame pause) needs a looping I2C program first. Asymmetry recorded:
  RX pacing protects only a master — a UART/I2C receiver cannot stop the
  far-end sender by not sampling. Engine suite 24/24, top suite 14/14.
  **Criticality: PROTOCOL-LEVEL VERIFICATION, recorded.**
- **F71 — CS-framed SPI is the normal MCU case, and the direction decides
  who paces.** CS is SPI's only framing, so arbitrary inter-frame gaps are
  legal; the MCU-side caveats are NSS pulse / NSS-ignored modes, DMA bursts
  (pacing granularity becomes the burst), minimum CS-high and the rare
  CS-high timeout. Engine master → MCU slave works with pacing or a ready
  line; MCU master → engine slave works for data (≈5–10 MHz receive,
  ≈2–4 MHz duplex) but not for flow control. Table in
  `docs/FLOW_CONTROL_STAGES.md`.
  **Criticality: INTEROP, recorded.**
- **F72 — one-page topology rule sheet.**
  `docs/TRANSLATION_TOPOLOGY.md`: for A(SPI) → B(UART), device A must be
  the SPI **slave** and the chip the master (so the chip owns SCLK/CS and
  can pace); the chip sets both `BIT_PERIOD`s; the slower byte rate
  governs; one CS per byte. If A is fixed as master, the chip needs a
  slave program (not shipped) and cannot pace, leaving firmware
  cooperation or rate matching. Referenced from README,
  `FLOW_CONTROL_STAGES.md` and `LIMITATIONS.md`.
  **Criticality: USAGE GUIDANCE, recorded.**
- **F73 — an SPI slave now exists and is verified end to end.**
  `programs/spi_slave.asm` is a mode-0, CS-framed, receive-only slave: it
  waits for CS low, then for each of eight `CLK_RISE` edges issues
  `SHIFT_IN ., 1` (sample MOSI), pushes the byte and waits for CS high.
  `test_spi_slave_cosim` drives two bytes from a behavioural master and is
  cycle-exact against `golden.py`; `test_translate_spi_slave_to_uart`
  clocks `0xA5 0x3C` in with an external master and the UART transmits
  exactly those bytes through the bridge. Envelope: each edge costs ~3–4
  cycles of synchroniser + `WAIT_COND` latency, so 1 MHz SCLK has wide
  margin and a few MHz is the ceiling. MISO is not driven (receive-only),
  and a slave cannot pace its master, so this path has no flow control.
  Engine suite 25/25, top suite 15/15. Corrects the earlier "no spi_slave
  program" statement in F54 / LIMITATIONS.
  **Criticality: MISSING ROLE CLOSED, verified.**

## Deferred (no board)

- FPGA bench witnesses for the zero-host SPI↔UART bridge and the chained
  USB packet.
- Board-level pin-class/pull-up checks.
