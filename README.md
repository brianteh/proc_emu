# Protocol Emulator — Tiny Tapeout / Jane Street competition entry

![gds](https://github.com/brianteh/proc_emu/actions/workflows/gds.yaml/badge.svg)
![docs](https://github.com/brianteh/proc_emu/actions/workflows/docs.yaml/badge.svg)
![test](https://github.com/brianteh/proc_emu/actions/workflows/test.yaml/badge.svg)
![fpga](https://github.com/brianteh/proc_emu/actions/workflows/fpga.yaml/badge.svg)

Open-source, general-purpose **protocol emulator ASIC** for the Tiny Tapeout
IHP CMOS5L shuttle: isolated microcoded engines plus shared protocol-assist
primitives (line codecs, bit-stuffer, DPLL edge-rebase, multi-poly CRC). The
shipped programs implement UART, SPI (master/slave modes 0–3), I²C and a
low-speed USB-style single-line reflex; the architecture is general, so other
wire protocols (e.g. JTAG/SWD/PS/2/CAN-style framing) and protocols that
didn't exist at tape-out are **firmware, not silicon** — they would be new
`.asm` programs, not fixed-function blocks.

**Current configuration (signed off 2026-12-19, `sram_g40` on branch
`sram256x32`, Metal4):** three engine slices, each with its own **256×32**
IHP two-port SRAM program store (`RM_IHPSG13_2P_256x32_c2_bm_bist`, full
8-bit program address path, 256-record edge capture in engine 2's store, and
MATCH byte-lane selection), 8-byte engine/host FIFOs, host SPI register bus
and 4×4 byte bridge. The Metal4 `sram_g40` route places the three tall
256×32 macros at the core corners with 10 µm halos, uses
`Project.GlobalPlacementOpts` (GRT-driven routability placement), restored
the spatial singleton tie-buffer tree, and derates Metal2 by 60 % in global
routing (`GRT_LAYER_ADJUSTMENTS = [0, 0.6, 0, 0, 0]`). A post-route
incremental ECO inserted one `sg13cmos5l_buf_8` on the long
`u_top.u_e1.dly_cnt[6]` net to remove the only max-cap/max-slew violation.
Final placed logic + macro area is **829,923 µm² = 68.69 %** of the
1,208,170 µm² core (541,123 µm² stdcell + 288,800 µm² macros; synthesis
estimate 472,180 µm²); setup WNS slow/typ/fast **+2.8383 / +7.0729 /
+9.5648 ns**, hold WNS slow/typ/fast **+0.2797 / +0.1240 / +0.0305 ns**,
0 setup/hold/max-slew/max-cap violations; TritonRoute DRC 0, KLayout DRC 0,
KLayout XOR 0, Netgen LVS clear, antenna 0 nets / 0 pins. Zero-delay
functional GLS is **59/59** and official Tiny Tapeout precheck passes
(10/10 checks) with no TopMetal1 layers. Evidence:
`docs/G40_HARDEN_SIGNOFF.md`, `docs/GLS_G40.md`, `docs/SRAM_VARIANT.md`.


Scope note: USB low-speed includes the single-line packet reflex (NRZI,
stuffing, CRC, both directions) **and** D+/D− pair mode implemented in
`src/pe_engine.v` (`CODEC_CFG[14]` `PAIR_EN`, golden-mirrored in
`tools/golden.py`; programs `usb_tx_pair.asm` and `manchester_pair.asm`, engine
and top tests). It is still signalling/packet level, not a USB device stack.
See `docs/USB_LS_PAIR_MODE.md`.

## Start here

**[`docs/INDEX.md`](docs/INDEX.md) is the documentation map** — the single
source of truth for which document is current, which is a dated record, and
which configuration each number describes. For verification, the map is
**[`verif/README.md`](verif/README.md)**.

Short path:

1. `docs/SETUP.md` — toolchain overview; Windows and Linux guides are
   `docs/SETUP_WINDOWS.md` / `docs/SETUP_LINUX.md`.
2. `docs/ISA.md` — the 32-bit microcode a protocol is written in (frozen v0).
3. `docs/DATA_PATH.md` — how a byte moves: two FIFOs, the shifter, the crossbar.
4. `verif/README.md` + `docs/VERIFICATION.md` — how everything is tested and
   what is not proven; `docs/TESTBENCH_QUALIFICATION.md` — how the testbenches
   themselves are qualified (static audit, mutation, negative controls, formal
   invariants, shell-runner false-positive checks: no shell testcases under
   `verif/` and no bare `echo PASS` scripts); `docs/PROTOCOL_INFERENCE.md` —
   host-side protocol inference from edge captures, external-tool feasibility
   and results.
5. `docs/CAPABILITY_TRANSLATOR.md` + `docs/DIFFERENTIATION.md` — emulator and
   translator, and the claims this entry defends.
6. `docs/SRAM_VARIANT.md` — the current three-engine SRAM configuration and
   its final `sram_g39` / `sram_vD` (Metal4) signoff (with the earlier `sram_vC`
   TopMetal1 and `sram_g38` signoff records kept for history). `docs/LIMITATIONS.md` is the dated envelope
   of the earlier **two-engine flop** record (`712,741 µm² = 58.99 %`,
   WNS +1.2463 ns, `docs/W4_PROGRESS.md`), not the current tree.

## What is implemented (current tree)

| Feature | Status |
|---|---|
| Three isolated microcoded engines, each with its own 256×32 two-port SRAM program store (`RM_IHPSG13_2P_256x32_c2_bm_bist`) | Implemented in `src/`; signed off in `sram_g40` (Metal4) |
| UART TX/RX 8N1, SPI master/slave **modes 0, 1, 2, 3**, I²C master open-drain write/read with clock stretch | Implemented as `.asm` programs; tested in cocotb and the rustdv UVM-analog testbench |
| 4×4 on-chip byte bridge (3 engines + host) | Implemented; tested for **UART↔SPI modes 0–3**, **SPI slave modes 0–3→UART**, **UART↔I²C**, **SPI modes 0–3↔I²C**; **matched vs unmatched sustained data-rate** cases included |
| Host SPI loader/register file, 8-byte host FIFOs (default; `FIFO_DEPTH`/`HOST_DEPTH` parameters), CPU byte port | Implemented and tested |
| Host-visible sticky overflow/error flags | Implemented: `HOST_TX_OVR` (`0x05` bit6), `ENG_TX_OVR` (engine `+0xB` bit6), `ENG_RX_OVR`/timeout/config/stuff/crcerr (engine `+0xC` bits16–20), global summary `0x0E`; global `0x02` clears all without touching FIFO contents |
| Edge capture in engine 2's 256×32 SRAM | Implemented (256 records; 9-bit count with high bits in CAP_STATUS[11:10]; arm/dump/full/overrun/start guard; UART decode from the capture log) |
| Host-side protocol inference from edge captures (`tools/capture_infer.py`) | Implemented 2026-12-17: raw 256-word SRAM capture parsing with `CAP_STATUS`/unknown-clock handling, UART/SPI/line-code inference, multi-capture consensus, jitter tolerance, ISA hints + `.sys` emission, VCD export cross-checked with sigrok and Linecraft; 5 real-capture `test_capture.py` inference tests |
| CRC-32/reflected, programmable stuff threshold, MATCH, LOAD_CNT/DEC_JNZ/FLAG_SYNC | Implemented, verified by co-sim + mutants (+ formal checks for CRC width/mask and stuff-threshold config; MATCH/LOAD_CNT/DEC_JNZ/FLAG_SYNC are not formally proved) |
| rustdv UVM-analog testbench (`verif/rustdv_tb/`) | Implemented with rustdv 0.3.0 as an Icarus VPI testbench: **4 test components** (HostRegisterTest, SpiModesTest, UartI2cTest, BridgeTest) with **85 scoreboarded transactions** |
| Marlin stress layer (`verif/marlin_stress/`) | Implemented with Marlin 0.21.1 direct-Verilator `cargo test`: **7 tests** (host-ID smoke, host-register stress, SPI-mode stress, UART→SPI and SPI→UART bridge stress, direct-model smoke, and host/engine overflow sticky flags; 4,932 randomized cases + 19 sticky checks) |
| SymbiYosys formal verification (`verif/formal/`) | Implemented: **4 k-induction proofs** (capture, FIFO, config/CRC, bridge/pin conflict) |
| USB low-speed | Single-line packet reflex + **D+/D− pair mode** (`CODEC_CFG[14]`, NRZI/stuffer/CRC, J/K/SE0 EOP; program `usb_tx_pair.asm`), verified engine and chip top |

## Verification at a glance

Everything is reproducible from WSL/Linux with:

```bash
bash tools/verify/run_all.sh                 # full verification (10 sections)
bash tools/verify/run_all.sh --no-mutants --no-synth
```

Individual layers:

```bash
bash tools/verify/run_lint.sh                # Verilator lint gate
bash tools/verify/run_cocotb.sh all both     # engine + top, Icarus + Verilator
bash tools/verify/run_rustdv.sh              # rustdv 0.3 UVM-analog testbench (Icarus VPI)
bash tools/verify/run_marlin_stress.sh       # Marlin 0.21.1 direct-Verilator stress (cargo test --release)
bash tools/verify/run_formal.sh              # SymbiYosys sby proofs
bash tools/verify/run_fpga_selftest.sh       # Verilog FPGA self-test bench (current RTL)
bash tools/verify/run_mutants.sh             # planted RTL defects -> suites must go red
bash tools/verify/run_sigrok_usb.sh          # external sigrok usb_signalling USB-LS pair check (needs sigrok-cli)
```

Recorded verification (2026-12-17/18; lint, static audit, engine Icarus, Marlin,
rustdv and FPGA self-test re-confirmed; the full rustdv and Marlin histories are
also recorded in `verif/README.md`):

- Engine cocotb suite: **48/48** on Icarus and **48/48** on Verilator (cycle-exact
  against `tools/golden.py` plus wire-level peers; includes SPI modes 0–3 and
  the three USB-LS pair-mode tests).
- Chip-top cocotb suite: **59/59** on Icarus and **59/59** on Verilator
  (includes `test_protocol_bridge.py`: 17 bridge-mode tests, the sustained
  rate tests: matched S5 45 produced / 44 delivered vs unmatched 102 produced /
  22 delivered, delivered words intact, the USB-LS pair/open-drain top
  test + 3 host/engine sticky-flag tests, and `test_capture.py` 10/10
  including host-side protocol inference for UART (8N1 multi-frame, 8E1),
  SPI modes 0..3, USB-NRZI, multi-capture consensus and inferred-BP `uart_rx`
  reception).
- Host-side capture inference (`tools/capture_infer.py --selftest` ->
  `CAPTURE_INFER_SELFTEST_OK`; external sigrok UART/SPI and Linecraft USB-NRZI
  cross-checks pass: `docs/PROTOCOL_INFERENCE.md`).
- rustdv UVM-analog testbench (`verif/rustdv_tb/`, rustdv 0.3.0 on Icarus VPI):
  **4/4 test components** pass with **85 scoreboarded transactions**
  (`HostRegisterTest`, `SpiModesTest`, `UartI2cTest`, `BridgeTest`; log ends
  `REGRESSION: PASS`).
- External sigrok USB-LS pair decode (`bash tools/verify/run_sigrok_usb.sh`,
  `sigrok-cli 0.7.2` + `usb_signalling` low-speed): **PASS**, `SIGROK_USB_SIGNALLING_PASS`
  — SOP + 41 wire bits (40 data + 1 stuff bit) + EOP, SYNC/PID/DATA/CRC
  `01`/`03`/`FF`/`B00F`.
- Marlin stress layer (`verif/marlin_stress/`, Marlin 0.21.1 direct Verilator):
  **7/7 tests** pass (1 `host_id_smoke` + 6 in `stress.rs`:
  `HOST_STRESS cases=4864 checks=4864`,
  `SPI_MODE_STRESS cases=32 bytes_each_dir=256`,
  `UART_TO_SPI_BRIDGE_STRESS cases=20`, `SPI_TO_UART_BRIDGE_STRESS cases=16`,
  `HOST_STICKY_FLAGS checks=19`, `MARLIN_SMOKE_OK`).
- SymbiYosys: **4/4** harnesses pass (`capture`, `fifo`, `config_crc`, `bridge`).
- Verilator lint: no errors and no `WIDTH*` / `LATCH` / `MULTIDRIVEN` /
  `UNOPTFLAT` / `CASEINCOMPLETE` warnings (remaining notices: 22 BLKSEQ,
  6 UNUSEDSIGNAL, 1 UNUSEDPARAM — the engine sticky wires are now used).
- Mutation suites: **35/35** planted defects killed across **7** scripts
  (including `tools/pair_sticky_mutants.sh`: 9 mutants for pair mode and
  sticky flags).
- Testbench qualification (re-audited 2026-12-18): `python3
  tools/verify/verify_testbenches.py` + `--selftest` pass; **0 shell testcases**
  under `verif/` (shell files are runners only), 15 shell runners audited for
  false-positive shell passes, and the selftest rejects a bare `echo TEST_PASS`
  script. Hardened runner checks: cocotb requires manifest
  `TESTS=PASS=expected`, `FAIL=0`, `SKIP=0`; Marlin requires 7 passed/0
  failed/0 ignored; rustdv requires 4 component rows; mutation requires a
  passing baseline plus exact 35/35 kills across 7 scripts; GL/PLS/RTL runners
  parse `results.xml`; SDF smoke requires `SDF_TB_PASS` (not just `vvp` rc).
  FPGA self-test is now an executed 10-section `run_all.sh` step
  (`FPGA_SELFTEST_PASS`); see `docs/TESTBENCH_QUALIFICATION.md`.
- Gate-level / timing evidence for the current netlist: zero-delay GLS
  **59/59** (`docs/GLS_G40.md`); routed-SPEF STA **+2.8383/+7.0729/+9.5648 ns
  setup WNS** and **+0.2797/+0.1240/+0.0305 ns hold WNS** slow/typ/fast,
  0 TNS/slew/cap violations (`docs/G40_HARDEN_SIGNOFF.md`); STA is the timing
  signoff.
- Formal verification drove two RTL corrections in `src/pe_engine.v`:
  simultaneous capture-arm + engine-start is refused, and FIFO clear
  (`ENG_CTRL[2]`) atomically overrides same-cycle pushes/pops at the single
  FIFO update site (preventing pointer/count divergence, the F65 error class).

The former self-written `verif/uvm_rs/` layer was replaced by the
`verif/rustdv_tb/` rustdv testbench (rustdv 0.3.0 is the external UVM-analog
framework; Marlin is the fast typed Verilator frontend used for the stress
layer). Historical references to `uvm_rs` in dated records are snapshots.

Several configurations and historical snapshots appear in the docs; always quote the configuration and date:

| Configuration | Engines | Program store | Area (placed logic + macro) | Utilisation | Setup WNS | Status |
|---|---|---|---|---|---|---|
| **`sram_g40` (current, Metal4, signed off 2026-12-19, branch `sram256x32`)** | 3 | 256×32 SRAM macros (`RM_IHPSG13_2P_256x32_c2_bm_bist`) | **829,923 µm²** (synthesis estimate 472,180 µm²) | **68.69 %** | **+2.8383 ns** slow (typ +7.0729, fast +9.5648; hold +0.0305 ns fast) | all signoff checks + official precheck 10/10 clear; GLS 59/59 |
| `sram_g39` / `sram_vD` (Metal4, 2026-12-17) | 3 | 64×32 SRAM macros | 713,144 µm² (synthesis estimate 490,279 µm²) | 59.02 % | +3.6863 ns slow (typ +7.2474, fast +9.2197; hold +0.0803 ns fast) | previous signoff + precheck clear; GLS 58/58 |
| `sram_vC` (previous, TopMetal1, 2026-12-17) | 3 | 64×32 SRAM macros | 712,130 µm² | 58.94 % | +5.1474 ns slow | superseded: TopMetal1 rejected by TT precheck; kept as history |
| `sram_g38` (previous signed off, 2026-12-16) | 3 | 64×32 SRAM macros | 705,284 µm² (synthesis estimate 604,531 µm²) | 58.38 % | +2.7034 ns slow (hold +0.0378 ns fast) | previous signoff record (`docs/GLS_G38.md`) |
| Week-4 record (`wokwi`, 2026-12-12) | 2 | 64×32 flops | 712,741 µm² | 58.99 % | +1.2463 ns | earlier configuration record (`docs/W4_PROGRESS.md`) |
| 4-engine SRAM study | 4 | SRAM | ~750–800 kµm² (estimate) | 62–66 % (estimate) | not built | `docs/SRAM_VARIANT.md` §"Could a fourth engine fit?" |

`docs/INDEX.md` §"Which configuration are you reading about?" says which
documents describe which. Historical counts in the week records are snapshots
at their dates; the current counts are the ones printed by the commands above.

Legacy entry points are retained for old notes (they run the current suites;
`tools/w3_build.sh` prints current counts): `bash tools/verify_w1w2.sh`,
`bash tools/w3_build.sh`, `bash run_rtl_test.sh`. Waveform capture/GTKWave and
FST→VCD conversion are in `docs/MANUAL_TESTING.md` and `docs/EXTERNAL_CROSSCHECK.md`.

---

## Tiny Tapeout template notes

This repository started from the Tiny Tapeout Verilog template. What still
matters:

- `info.yaml` declares `source_files` and `top_module` — update it when `src/`
  changes.
- `docs/info.md` is the datasheet text shown on the chip page.
- `test/` is now only a pointer: the stale template smoke bench was removed and
  **this project's suites live in `verif/`** (engine, chip top, rustdv,
  Marlin stress, formal), as mapped in `verif/README.md` and `docs/INDEX.md`.
- **Provenance.** This project began from the Tiny Tapeout Verilog template
  (Apache-2.0). The template's 67 commits were removed when the repository
  history was re-rooted on 2026-12-13, so the commit authors no longer include
  the template maintainers; the licence, the SPDX headers and the file layout
  it provided are unchanged. Hashes cited in the week records are mapped in
  `docs/HISTORY.md`.
- Upstream: [tinytapeout.com](https://tinytapeout.com),
  [FAQ](https://tinytapeout.com/faq/),
  [local hardening guide](https://www.tinytapeout.com/guides/local-hardening/).
