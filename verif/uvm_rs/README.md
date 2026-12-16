# Rust UVM-like verification layer (`pe_uvm`)

> **Tooling assessment (2026-12-17):** Marlin 0.21.1 has been added as the
> high-volume stress layer in `verif/marlin_stress/` (direct Verilator from
> Rust, much faster than a Python/cocotb loop for many short cases). Marlin is
> a typed simulation frontend, not a UVM methodology library. **rustdv 0.3** is
> the recommended successor to this self-written UVM-like crate (phases,
> factory, config DB, TLM ports, sequences, coverage, Icarus/Verilator VPI);
> this zero-dependency layer remains until the rustdv testbench port/vendored
> Verilator host lands.

A Rust testbench library that drives the **real Verilated `pe_top` RTL**
through a small C ABI bridge, with UVM-style testbench structure rather than a
Python wrapper.

## Layout

- `build.rs` — invokes Verilator (`--cc`, `-DPE_SRAM_BEHAV`, `pe_top`), builds
  `libverilated.a` / `libVpe_top.a`, compiles `src/cpp/pe_sim.cpp` and links
  the static libraries into the Rust crate.
- `src/cpp/pe_sim.cpp` — minimal C ABI (`pe_sim_new/free/step/get outputs`).
- `src/sim.rs` — safe `Sim` wrapper (clock step, synchronous reset sequence,
  `Outputs`).
- `src/uvm.rs` — UVM-like primitives: `Transaction` vocabulary, `Sequencer`,
  `Driver`, `Monitor`, `Agent`, ordered `Scoreboard`, named-goal `Coverage`,
  and `Env` (scoreboard + coverage + summary).
- `src/bfm.rs` — bus-functional models: host SPI register-bus BFM/loader,
  `SpiPeer` (CPOL/CPHA modes 0–3), `I2cTarget` (open-drain ACK + stretch),
  external SPI-master waveform builder, UART waveform/decode + monitor,
  `WaveWire`, and concrete wire peers.
- `tests/` — integration tests:
  - `uart_i2c.rs`: host/register agent, UART TX/RX, I²C master write/read with
    clock stretch;
  - `spi_modes.rs`: SPI master 0–3 and SPI slave 0–3;
  - `bridge.rs`: all 17 protocol bridge cases (UART↔SPI modes 0–3, SPI
    slave→UART modes 0–3, UART↔I²C, SPI↔I²C modes 0–3);
  - `rates.rs`: sustained S5→S5 bridge at matched service rate (no drops) vs
    unmatched sustained rate (buffer-then-drop expected), mirroring the Python
    top-suite rate tests.

## Run

```bash
bash tools/verify/run_rust_uvm.sh
# or inside WSL working copy:
cd ~/asic/protoemu/verif/uvm_rs
PATH="$HOME/.cargo/bin:$PATH" cargo test -- --test-threads=1 --nocapture
```

Requirements: `cargo`/`rustc` (in `~/.cargo/bin`), `verilator`, `g++`, `make`,
and the repository's Python assembler (used on demand to build `build/*.bin` if
not already assembled).  The test bodies share a process-local mutex because
the Verilated model is single-threaded in this integration.
