# Tools map

The core toolbench is intentionally small; verification entry points are
grouped under `tools/verify/`.

## Core toolbench (used by tests and the flow)

| Tool | Purpose |
|---|---|
| `tools/asm.py` | Assembles `programs/*.asm` to `.bin` / `.hex` / `.lst` / `.cfg.json` (ISA encoder; shared opcode table with the golden model) |
| `tools/golden.py` | Cycle-accurate Python reference model of the engine (RTL co-sim oracle) |
| `tools/sysgen.py`, `tools/sysgen_selftest.py` | `.sys` system manifest generator + admission/refusal self-tests |
| `tools/verify/run_all.sh` | One-command verification entry point for judges |
| `tools/verify/run_lint.sh` | Verilator lint gate (errors + width/latch/multi-driver/loop/case classes) |
| `tools/verify/run_cocotb.sh` | Assemble all programs and run engine/top cocotb on Icarus and/or Verilator |
| `tools/verify/run_rustdv.sh` | Build/run the rustdv 0.3 UVM-analog testbench on Icarus VPI (`verif/rustdv_tb/`) |
| `tools/verify/run_marlin_stress.sh` | Run the Marlin 0.21.1 direct-Verilator stress suite (`cargo test --release`) |
| `tools/verify/run_formal.sh` | Run all SymbiYosys formal proofs and collect logs |
| `tools/verify/run_mutants.sh` | Run all mutation suites and require every planted RTL defect to be killed |

## Verification helpers / legacy entry points

| Script | Status / purpose |
|---|---|
| `tools/w1_build.sh`, `tools/verify_w1w2.sh` | Legacy Week-1/2 wrappers (kept for historical command compatibility; new work uses `tools/verify/run_all.sh`) |
| `tools/w3_build.sh` | Legacy Week-3 full package (still finds the current suites, report counts change) |
| `tools/*_mutants.sh` | Individual mutation suites (`w2`, `w3`, `crc32`, `stuff_thr`, `misc`, `capture`); `run_mutants.sh` runs them all |
| `tools/fst_to_vcd.py`, `tools/wave.sh`, `tools/wave_check.py` | Waveform conversion / GTKWave save-file helpers (see `docs/MANUAL_TESTING.md`) |
| `tools/rx_debug.py`, `tools/i2c_debug.py`, `tools/usb_rx_debug.py`, `tools/usb_tx_debug.py` | Waveform debug probes |
| `tools/drt_*.py`, `tools/drt_*.sh`, `tools/run_sram_harden.sh`, `tools/or_probe.*` | Hardening / DRT analysis utilities (see `docs/DRT_CONVERGENCE.md`, `docs/VIEWING_LAYOUT.md`) |

Top-level repository helpers: `sync_wsl.sh` (Windows → WSL working-copy sync),
`env.sh` (toolchain paths), `run_rtl_test.sh` (legacy top smoke runner; prefer
`tools/verify/run_cocotb.sh`).  The template `test/` directory now only points
to this verification stack; the old example smoke test is gone.
