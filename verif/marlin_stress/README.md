# Marlin stress-test layer

`pe_marlin_stress` is the high-volume Rust stress suite for the chip top.  It
uses [Marlin](https://github.com/ethanuppal/marlin) 0.21.1 (`marlin` crate,
MPL-2.0) to invoke Verilator directly from `cargo test`: no Python, no cocotb
Makefile, no VPI per-cycle loop.  Marlin generates a typed Rust `PeTop` struct
for every `pe_top` port and caches the compiled shared library between runs.

Why Marlin here (and not as the UVM layer): Marlin is a fast typed hardware
simulation frontend, not a UVM methodology library.  It is excellent for
thousands of short repeated cases; the UVM-like structure (phases, factory,
configuration DB, TLM analysis ports, sequences, scoreboards) belongs in
`rustdv` or another real methodology layer.

## Layout

- `src/lib.rs` — `#[verilog(...)] struct PeTop`, Marlin runtime setup, host SPI
  BFM, program/config loader, CPOL/CPHA `SpiPeer`, UART waveform/decode, and
  the pluggable `Wire` hook.
- `src/pe_sram_256x32_marin.v` — behavioural 64×32 two-port store matching
  `PE_SRAM_BEHAV`; Marlin does not expose Verilator `-D` flags, so this module
  replaces the PDK macro branch at Verilator compile time.
- `tests/stress.rs` — randomized high-volume stress tests:
  - `host_register_stress_many_cases`: 256 reset/config cases with random
    global register + per-engine CRC_HI/IN_MAP write/read checks;
  - `spi_mode_matrix_stress`: SPI master modes 0..3 × 8 seeds × 8 random bytes
    each direction (256 full-duplex bytes per direction);
  - `uart_spi_bridge_stress`: UART→SPI master modes 0..3 and SPI master→UART
    modes 0..3 randomized bridge cases;
  - `host_overflow_sticky_flags`: full host/engine TX FIFO pushes set the
    sticky overflow bits (0x05/0x0B bit6, 0x0E bits 4/11), 0x02 clears them
    without emptying the FIFOs;
  - `smoke_direct_model`: fast ID readback sanity check.
- `tests/smoke.rs` — minimal Marlin runtime smoke test.

## Run

```bash
bash tools/verify/run_marlin_stress.sh
# or inside the WSL/Linux working copy:
cd ~/asic/protoemu/verif/marlin_stress
PATH="$HOME/.cargo/bin:$PATH" cargo test --release -- --nocapture --test-threads=1
```

Requirements: Rust/cargo (1.85+; `~/.cargo/bin`), Verilator 5.025+, GNU make,
a C++ compiler, and network access on the first run to fetch Marlin crates
from crates.io (afterwards Cargo caches them).  The runner prints per-test
`*_STRESS cases=... elapsed_ms=...` lines and writes
`build/logs/marlin_stress.log`.
