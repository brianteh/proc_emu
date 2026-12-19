# Z7-Lite hardware bench — JTAG/AXI on-chip test controller

> **Status:** working and measured on the board (2026-12-17).
> RTL under test: current `sram_vC` / `sram_g39` baseline (`ab84515`,
> three engines with behavioural `PE_SRAM_BEHAV` 64×32 stores).
> Board: MicroPhase Z7-Lite, XC7Z010-1CLG400C, 50 MHz `PL_CLK_50M = N18`.
> Bench bitstream: `fpga/build/z7010_bench.bit` (built by
> `fpga/build_bench.tcl`). **29/29 hardware tests pass.**

This bench emulates the hardened design on the FPGA and drives the chip's
real host SPI and 19 vpins from a controller **inside the FPGA fabric**
reached over the existing USB-JTAG cable. No Pico, extra FT232H, USB-UART
firmware or JP1 wiring is needed: the board only needs USB-JTAG connected.
The board's USB-UART (PS MIO UART) and USB host port are unused.

---

## 1. Architecture

```
PC Python (fpga/bench_hw.py, fpga/hw_bench_tests.py)
        │  persistent xsdb session: mrd/mwr on target "JTAG2AXI"
        ▼
USB-JTAG (Digilent/FT232H)
        ▼
z7010_bench_top  (50 MHz N18, reset button P16, LEDs)
  ├─ jtag_axi_0   Xilinx JTAG-to-AXI Master IP, PROTOCOL=2 (AXI4-Lite)
  └─ bench_core
       ├─ AXI4-Lite slave + register file
       ├─ bench_host_spi       mode-0 master, 3.125 MHz SCLK, 5-byte frames
       ├─ bench_pattern_gen    4096-entry RLE pin-pattern player (vpins 0..12)
       ├─ bench_recorder       4096-entry 19-vpin edge recorder (cycle deltas)
       ├─ 2 × bench_bram_1w1r  pattern RAM + recorder RAM (BRAM)
       └─ tt_um_protoemu       the real hardened RTL (chip top)
```

`bench_core` is independent of the JTAG IP, so `fpga/z7010_tb_bench.v` can
simulate it under Icarus with a small AXI-Lite BFM (no Vivado IP needed).

### Pin model

The 19 chip vpins are resolved inside `bench_core` as wired-AND with
pull-ups:

| vpins | Model |
|---|---|
| `0..4` (`ui_in[7:3]`, input-only) | pad = `~ext_low[bit]` |
| `5..12` (`uio[7:0]`, bidirectional) | pad = `~((uio_oe & ~uio_out) | ext_low[bit])` |
| `13..18` (`uo_out[7:2]`, output-only) | pad = DUT output |

Host SPI uses the real chip pins `ui_in[2:0]` (CS_N/SCLK/MOSI) and
`uo_out[0]` (MISO); `uo_out[1]` is the host IRQ (readable in
`BENCH_STATUS[6]`). Host SPI timing uses SCLK half = 8 clocks
(3.125 MHz at 50 MHz), well inside the chip's 3-framer synchronizer and
the documented <= 6 MHz limit.

---

## 2. Register map (AXI4-Lite byte offsets)

| Offset | Name | Access | Function |
|---|---|---|---|
| `0x0000` | `BENCH_ID` | RO | `0x5A374231` ("Z7B1") |
| `0x0004` | `BENCH_STATUS` | RO | `[0]` spi_busy, `[1]` spi_done, `[2]` pat_busy, `[3]` pat_done, `[4]` rec_active, `[5]` rec_full, `[6]` host_irq, `[7]` dut_rst_hold |
| `0x0008` | `BENCH_CTRL` | WO | `[1]` 1 holds the DUT in reset, 0 releases |
| `0x0010` | `SPI_TX_DATA` | RW | 32-bit write data (bytes 1..4) |
| `0x0014` | `SPI_CMD` | WO | `[7]` R/W, `[6:0]` address; writing starts one 5-byte frame |
| `0x0018` | `SPI_RX_DATA` | RO | MISO bytes 1..4 of the last frame |
| `0x001C` | `SPI_STATUS` | RO | `[0]` busy, `[1]` done (cleared on next start) |
| `0x0020` | `PAT_CTRL` | WO | `[0]` start, `[1]` abort (return pins to manual) |
| `0x0024` | `PAT_LEN` | RW | number of pattern entries (0..4096) |
| `0x0028` | `PAT_MANUAL` | RW | `[12:0]` ext_low level while idle |
| `0x002C` | `PAT_STATUS` | RO | `[0]` busy, `[1]` done |
| `0x0030` | `REC_CTRL` | WO | `[0]` start (clear+arm), `[1]` stop, `[2]` clear |
| `0x0034` | `REC_COUNT` | RO | entries recorded (0..4096) |
| `0x0038` | `REC_STATUS` | RO | `[0]` active, `[1]` full |
| `0x003C` | `PINS_LIVE` | RO | `[18:0]` current resolved vpins |
| `0x0040` | `EXT_LOW_LIVE` | RO | `[12:0]` current external pull-low drive |
| `0x1000..0x4FFF` | `PAT_MEM` | WO | 4096 × 32-bit pattern entries |
| `0x5000..0x8FFF` | `REC_MEM` | RO | 4096 × 32-bit recorder entries |

### Pattern entries

`word = {3'b0, ext_low[12:0], hold_minus1[15:0]}`; the pin level is held
for `hold_minus1 + 1` clock cycles (1..65536). Entries are prefetched
through an 8-entry FIFO from BRAM so back-to-back `hold=1` entries play
without bubbles. After a pattern completes the last entry's level is held
until the next start or abort; `PAT_CTRL[1]` (abort) plus `PAT_MANUAL`
returns the pins to an idle level. `ext_low` bit `b` pulls vpin `b` low
through the wired-AND model.

### Recorder entries

`word = {delta_cycles[12:0], pins[18:0]}` where `pins` is
`{vpins 18..13, vpins 12..5, vpins 4..0}`. Entry 0 is the initial state at
`t=0` (delta 0); every later entry is written when any pin changes, with
the delta since the previous entry. If no edge occurs for 8191 cycles a
resync entry with the same pins and delta 8191 is written so long idle
gaps keep timing. Recording stops at 4096 entries (`full=1`, no wrap).

---

## 3. Build, program and run

```powershell
# Build (Vivado 2024.1; creates jtag_axi IP with AXI4-Lite protocol)
vivado -mode batch -source fpga/build_bench.tcl

# Program the board over USB-JTAG
vivado -mode batch -source fpga/program_bench.tcl

# Sanity check and run hardware tests
python fpga/bench_hw.py id          # 0x5a374231
python fpga/bench_hw.py host-id 0   # host SPI ID = 0x50450001
python fpga/hw_bench_tests.py --list
python fpga/hw_bench_tests.py       # all tests (results in build/hw_bench_results.json)
```

Requirements on the PC: Vivado 2024.1 `xsdb.bat`/`hw_server` and Python 3
(standard library only for the driver and tests). Set `XSDB_BAT` if xsdb
is not at the default path. `bench_hw.py` finds the `JTAG2AXI` target
number dynamically (currently 6) from `xsdb` `targets`.

The build writes `fpga/build/z7010_bench.bit` plus
`bench_utilization.rpt`, `bench_timing.rpt` and `bench_drc.rpt`.
`fpga/build/` is git-ignored; the build project directory is recreated
under `fpga/build/bench_proj/`.

### Measured fit and timing (z7010_bench_top, 2026-12-17)

| Resource | Used | Available | Util % |
|---|---:|---:|---:|
| Slice LUTs | 7,347 | 17,600 | 41.74 % |
| — LUT as logic | 7,077 | 17,600 | 40.21 % |
| — LUT as memory (LUTRAM) | 270 | 6,000 | 4.50 % |
| Slice registers | 5,502 | 35,200 | 15.63 % |
| Block RAM tiles | 13 | 60 | 21.67 % |
| DSP48 | 3 | 80 | 3.75 % |
| Bonded IOB | 4 | 100 | 4.00 % |

- Timing constraints met: setup worst slack **+7.660 ns**, hold worst
  slack **+0.007 ns** at 50 MHz.
- Synthesis/implementation 0 errors, 0 critical warnings; `report_drc`
  has only non-critical warnings/advisories (DSP pipelining suggestions,
  JTAG-IP LUT equation checks, PS7 not used, write-first BRAM notes).
- The three DUT SRAMs elaborate behaviourally via `PE_SRAM_BEHAV`
  (same 3 BRAM36 + 3 DSP48 inference as the earlier current-RTL build);
  the bench controller adds 8 BRAM tiles (two 4096×32 memories), about
  1.5 k LUTs and 1.2 k registers over the header build.

### Simulation self-check (no Vivado IP)

Run from the repository root (Icarus Verilog 11):

```bash
iverilog -g2012 -DPE_SRAM_BEHAV -o /tmp/bench.vvp \
  src/project.v src/pe_top.v src/pe_engine.v src/pe_sram_256x32.v \
  src/pe_sync.v src/spi_slave.v \
  fpga/bench_bram_1w1r.v fpga/bench_host_spi.v fpga/bench_pattern_gen.v \
  fpga/bench_recorder.v fpga/bench_core.v fpga/z7010_tb_bench.v
vvp /tmp/bench.vvp        # BENCH_SIM_PASS
```

The simulation drives `bench_core`'s AXI-Lite port directly and checks
host SPI ID/registers, UART RX decode from pattern playback, recorder
edge/delta timing and engine-2 capture.

---

## 4. Hardware test results — 29/29 passed (2026-12-17)

Run command: `python fpga/hw_bench_tests.py` (board on `z7010_bench.bit`,
50 MHz clock). Total wall time is about 22 s over JTAG; results are saved
to `build/hw_bench_results.json`, and hardware capture dumps used by
`tools/capture_infer.py` are saved to `build/hw_capture_*.json`.

### Host interface and flow control (ports all 12 `verif/top/test_top.py` tests)

| Test | Origin / what it verifies |
|---|---|
| `bench_host_registers` | `test_top_id_and_registers` + `test_crc_hi_config_roundtrip`: bench ID, host-spi ID, BRIDGE_EN/ROUTE3 readback, per-engine packed CRC_HI roundtrip, CRC_POLY/CRC_RESID low half |
| `uart_tx_decode_recorder` | `test_uart_tx_from_engine_fifo`: load `uart_tx`, push 0xA7, decode UART TX waveform from the on-chip recorder (BP=16) |
| `bridge_host_tx_to_uart` | `test_bridge_host_tx_to_uart`: route HOST_TX -> engine 0 UART TX, push 0x11/0x22/0x33, decode all three frames from recorder |
| `spi_uart_zero_host_bridge` | `test_spi_uart_zero_host_bridge`: host TX -> E0 `uart_tx` -> same-vpin pad loopback (E1 `uart_rx` DIN=8) -> host RX; bytes 0x5A/0xA5/0x00 in order |
| `host_tx_fifo_wraps` | `test_host_tx_fifo_wraps_without_reordering`: 24 bytes through HOST_TX -> UART, decode all 24 in order |
| `host_rx_fifo_wraps` | `test_host_rx_fifo_wraps_without_reordering`: 20 UART frames -> E1 `uart_rx` -> HOST_RX, popped in order |
| `host_tx_overflow_flags` | `test_host_tx_overflow_flag_and_clear`: 9th HOST_TX push dropped, sticky 0x05[6] and 0x0E[4], 0x02 clears without emptying |
| `engine_tx_overflow_flags` | `test_engine_tx_overflow_flag_and_clear`: engine 0 TX FIFO overflow sticky (0x1B[6], 0x0E[11]), isolation from engine 1, 0x02 clear keeps data |
| `engine_rx_overflow_flags` | `test_engine_rx_overflow_flag_and_clear`: 9 UART frames on each engine 0/1/2, count=8/full, RX_STATUS[16], 0x0E[8+eng], isolation, clear, halt |
| `usb_tx_pair_hardware` | `test_usb_tx_pair_pins_and_open_drain`: D+ vpin 8 / D- open-drain vpin 9, CODEC_CFG=0x4215, recorder trace decoded in Python: J/K complement, SYNC 0x01, PID 0x03, payload 0xFF, CRC-16/CCITT, stuffing, EOP SE0 >= 2 bits, idle J tail |

### Protocol decoding

| Test | What it verifies |
|---|---|
| `decode_uart_rx_fifo` | `uart_rx` on engine 1, pattern-driven 8N1 0xA5 at BP=64, RX FIFO contains 0xA5 |
| `bridge_uart_rx_to_host` | `test_bridge_uart_rx_to_host`: two frames 0x3C/0xC3 through engine 1 -> bridge -> HOST_RX in order |
| `decode_async8n2_rx` | made-up A82 receiver (`madeup_async8n2_rx`) decodes pattern-driven 0x5A (8 data + 2 stop) |
| `decode_spi_slave_modes` | `spi_slave_mode0..3` decode two pattern-driven frames 0xA5/0x3C for all CPOL/CPHA modes (HALF=24) |

### Translation through the real 4×4 bridge

| Test | Origin / what it verifies |
|---|---|
| `translate_spi_slave_to_uart_modes` | `test_bridge_spi_slave_modeX_to_uart` / `test_translate_spi_slave_to_uart`: external SPI waveform modes 0..3 -> `spi_slave_modeX` -> bridge source 0 -> dest 1 -> `uart_tx`; recorder decodes 0xA5, 0x3C on UART TX pin |
| `translate_uart_to_spi_master_modes` | `test_bridge_uart_to_spi_master_modeX`: pattern UART 0x77 at BP=64 -> E1 `uart_rx` -> bridge source 1 -> dest 0 -> `spi_master_modeX`; recorder waveform decoded in Python for all 4 modes (MOSI=0x77); with MISO held low, engine RX FIFO gets 0x00 |
| `translate_sync5_to_a82` | made-up S5 master (`madeup_sync5`, 5-bit MSB-first, engine-clocked) sends 0xA5>>3=0x14 (decoded from recorder); MISO released high -> RX=0x1F -> bridge -> `madeup_async8n2_tx` transmits 0x1F on A82 |
| `translate_async8n2_to_async8n2` | `test_translate_async_to_async`: A82 0x5A at BP=64 into engine 1 -> bridge -> engine 0 A82 TX at BP=16 (rate conversion), decoded from recorder as 0x5A |
| `translate_spi_uart_both_directions` | `test_translate_spi_uart_both_directions`: E0 UART TX, E1 UART RX, E2 `spi_slave_io`; routes E1 RX->E2 TX and E2 RX->E0 TX; UART 0xA5 -> MISO byte 0xA5 and simultaneous SPI MOSI 0x5A -> UART byte 0x5A, decoded from recorder |

### Edge capture and host-side inference (ports all 10 `verif/top/test_capture.py` tests)

| Test | What it verifies |
|---|---|
| `capture_records_edges` | 8 pattern edges held 4 cycles; CAP_STATUS count=8, full/overrun/armed clear, levels alternate, all timestamp deltas = 4 |
| `capture_stops_when_full` | 80 edges -> count=64, full=1, overrun=1, all 64 records non-zero |
| `capture_is_passive` | capture armed while engine 0 `uart_tx` sends 0xA7: UART decoded unchanged, capture count > 0 |
| `capture_blocks_engine2_start` | while armed, engine-2 start is refused (host status run2=0); stop clears armed |
| `capture_decodes_uart_frame` | capture 8N1 0xA5 at BP=16 from vpin 3; decode start bit, 8 data bit centres and stop bit from the raw capture log alone |
| `capture_infer_uart_and_run_engine` | arm capture, pattern 8N1 0xA5 BP=64, dump raw words -> `capture_infer.infer_uart` returns bit_period 64 / bytes [0xA5] with unknown clock; configure `uart_rx` with inferred period and receive a new frame -> 0xA5 |
| `capture_infer_spi_mode0` | pattern mode-0 SPI byte 0x9B on vpins 4/3; `infer_spi` returns clk=4, data=3, CPOL=0, CPHA=0, mode=0, half=8, bit=16, bytes [0x9B] |
| `capture_infer_usb_nrzi` | pattern NRZI + USB stuffing at BP=16 on vpin 3; `infer_linecode` returns codec usb_nrzi, BP=16, data bits, stuffed_symbols>=1 |
| `capture_infer_uart_variants_and_multi` | hardware snapshots for two 8N1 frames (0xA5,0x3C), one 8E1 frame (0xA5, parity even), and two-capture consensus with third 8N1 0x0F |
| `capture_infer_spi_modes_and_bytes` | two-byte (0x9B,0x5A) captures for SPI modes 0..3; `infer_spi` recovers role pins, CPOL/CPHA/mode, half=8, bytes in order |

### External sigrok USB-LS decode of the hardware capture

`fpga/usb_sigrok_hw.py` captures the same USB-LS pair packet on the board,
exports scalar `usb_dp`/`usb_dm` VCD (vpin 8/9, 50 MHz cycles rescaled 25/6
to USB low-speed 1.5 Mbit/s), runs `sigrok-cli` with
`usb_signalling:signalling=low-speed`, and checks the annotation stream
with `tools/sigrok_usb_pair.py check`:

```powershell
python fpga/usb_sigrok_hw.py
# sigrok usb_signalling PASS: SOP + 41 wire bits (40 data + 1 stuff bit) + EOP;
# SYNC=00000001 PID=0x03 DATA=0xff CRC16=0xb00f (crc_hqx match); 45 J/K/SE0 symbols
# HARDWARE_SIGROK_USB_LS_PASS
```

On this machine `sigrok-cli 0.7.2`/`libsigrok 0.5.2` lives in the Ubuntu
WSL `~/sigrok-local`; the script invokes it through WSL if not on PATH.
The RTL simulation external check (`bash tools/verify/run_sigrok_usb.sh`)
also passes with the same 41-bit / SYNC=0x01 / PID=0x03 / DATA=0xFF /
CRC16=0xB00F result.

---

## 5. Scope and caveats

- **Reactive peers are not in the bench wrapper.** The FPGA bench has a
  pattern player (timed stimulus) and an edge recorder, not a reactive SPI
  slave / I2C target / S5 responder. Tests needing a peer that reacts
  cycle-by-cycle to DUT-generated clock/CS (for example variable MISO
  bytes in `test_bridge_spi_master_mode*_to_uart`,
  `test_bridge_uart_i2c_bidirectional`, `test_bridge_spi_i2c_mode*`, and
  S5 peer returning 0xB6) remain covered by the RTL cocotb suites. The
  hardware tests cover the DUT-master paths open-loop (TX waveform
  decoded, static MISO levels checked).
- The chip top under test is the real current RTL with behavioural
  two-port SRAM (`PE_SRAM_BEHAV`), matching the FPGA elaboration for the
  three 64×32 stores. ASIC signoff evidence for `sram_vC`/`sram_g39`
  remains the GLS/harden record in `docs/GLS_VC.md`,
  `docs/G39_HARDEN_SIGNOFF.md` and `docs/SRAM_VARIANT.md`; this bench is
  a hardware functional vehicle, not a timing signoff of the ASIC
  floorplan.
- The pad model uses pull-ups and wired-AND for every vpin, matching
  open-drain buses (I2C, USB D-, deferred outputs) and normal push-pull
  pins. `ext_low` can pull vpins 0..12 low; vpins 13..18 are output-only.
- Pattern/recorder memories and all state survive a DUT reset;
  `Bench.dut_reset()` in `bench_hw.py` also parks `ext_low` at 0 and
  clears the recorder so tests start clean.
- The JTAG-to-AXI target is a pure PL core; the Zynq PS (USB host/UART)
  is not configured or used. `xsdb` starts a `hw_server` itself; no
  persistent Vivado GUI is needed.

## 6. File map

| File | Purpose |
|---|---|
| `fpga/build_bench.tcl` | Vivado project build: sources + `z7010_bench.xdc` + JTAG-to-AXI IP (AXI4-Lite), reports and `z7010_bench.bit` |
| `fpga/program_bench.tcl` | Program `fpga/build/z7010_bench.bit` over USB-JTAG |
| `fpga/z7010_bench_top.v` | Z7-Lite top: reset/heartbeat, JTAG-to-AXI IP, `bench_core` |
| `fpga/z7010_bench.xdc` | N18 clock, P16 reset key, P15/U12 LEDs |
| `fpga/bench_core.v` | AXI4-Lite register map, pad resolver, DUT + submodules + BRAMs |
| `fpga/bench_host_spi.v` | Host SPI mode-0 master (5-byte frames, 3.125 MHz SCLK) |
| `fpga/bench_pattern_gen.v` | RLE pattern player with prefetch FIFO |
| `fpga/bench_recorder.v` | 19-vpin edge-change recorder with cycle deltas |
| `fpga/bench_bram_1w1r.v` | Simple dual-port BRAM wrapper (maps to RAMB36) |
| `fpga/bench_hw.py` | Persistent xsdb/AXI driver: host SPI, pattern, recorder, capture dump, DUT reset |
| `fpga/hw_bench_tests.py` | 29 hardware tests (decode, translation, edge capture, host/flow, USB pair) |
| `fpga/usb_sigrok_hw.py` | Capture USB-LS pair from the board, write a rescaled VCD and verify with sigrok `usb_signalling` |
| `fpga/z7010_tb_bench.v` | Icarus simulation bench for `bench_core` (no Vivado IP) |

## 7. Suggested next steps

- Add reactive peer blocks to `bench_core` for SPI slave/I2C target/S5
  responder to port the remaining `test_protocol_bridge.py` / `translate`
  peer-driven tests onto hardware.
- For external pin probing, wire the 19 vpins to JP1 and add an optional
  output header map; the current bench intentionally needs only USB-JTAG.
