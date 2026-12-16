# rustdv testbench (`pe_rustdv_tb`)

This crate replaces the former self-written `verif/uvm_rs/` layer.  It is a
[rustdv 0.3.0](https://github.com/rustdv/rustdv) UVM-analog testbench for the
real `pe_top` RTL, loaded by Icarus Verilog as a VPI library (rustdv's
reference simulator).

## What uses rustdv (not custom code)

- `#[derive(Component)]` component tree and phases (`build`/`connect`/`run`),
  RAII objections (`ctx.raise_objection`), `ConfigDb`, and the sequence
  factory (`set_seq_override`, `create_seq`).
- TLM `AnalysisBus`/`PublishPort`/`SubscribePort`, `Sequencer` +
  `SeqItemPort` rendezvous, and `Sequence` bodies.
- rustdv coroutines (`falling_edge().await`, `Clock`, `Timer`, typed
  `LogicHandle::get_u64`/`set_u64`), its test runner, colored sim-time logs,
  timeouts and xUnit result output.
- Scoreboard/predictor, command/result monitors, and coverage collector as
  components in `src/env.rs`; driver/monitor/coverage logic is standard Rust
  over rustdv ports and transactions.

`src/bfm.rs` holds only the project-specific BFM: pe_top signal handles, a
clocked host-SPI register-bus loader, and spec-level SPI/UART/I2C/S5 peers.

## Tests (4 rustdv test components, 85 scoreboarded transactions)

| Test | Sequence | Coverage checked by the component |
|---|---|---|
| `HostRegisterTest` | 64 random host register write/readback checks (`HostRegSeq`) | `host_reg` |
| `SpiModesTest` | SPI master modes 0..3 + SPI slave modes 0..3, random full-duplex bytes (`SpiModesSeq`) | all 4 `spi_master_modeN` + all 4 `spi_slave_modeN` bins |
| `UartI2cTest` | UART TX, UART RX, I2C write/read with target clock stretch (`UartI2cSeq`) | `uart_tx`, `uart_rx`, `i2c_master`, `i2c_stretch` |
| `BridgeTest` | UART→SPI and SPI→UART modes 0..3 + sustained S5 rate matched/unmatched (`BridgeSeq`) | all 8 bridge mode/direction bins + `rate_matched`/`rate_unmatched` |

The scoreboard recomputes every expected result from the request transaction
(`items::predict`) and compares it with the monitor stream; every test checks
its required coverage bins and fails if none of its bins were hit.

Full UART/I²C/SPI bridge matrix (17 cases) and exhaustive protocol checks remain
in the cocotb top suite; high-volume randomized stress lives in
`verif/marlin_stress/` (Marlin 0.21.1).

## Run

```bash
bash tools/verify/run_rustdv.sh
# or inside the synced WSL working copy:
bash ~/asic/protoemu/verif/rustdv_tb/sim/run.sh
```

The runner builds the cdylib (`cargo build --release`), copies it as
`pe_rustdv_tb.vpi`, compiles the five RTL sources with
`iverilog -g2012 -DPE_SRAM_BEHAV -s pe_top`, and runs
`vvp -M <build> -m pe_rustdv_tb`.  It requires Rust/cargo (1.85+), Icarus
Verilog (SystemVerilog 2012) and network access on the first build to fetch
rustdv 0.3.0 from crates.io (locked in `Cargo.lock`).  Generated build files and
logs stay under `/tmp/rustdv-$(id -u)/` and `build/logs/rustdv_tb.log`.
