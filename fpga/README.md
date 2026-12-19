# FPGA bench — MicroPhase Z7-Lite (XC7Z010-1CLG400C)

> **Status:** bench port / dated measurements. The committed bitstreams and
> fit numbers in `fpga/build/` (2026-12-13) were generated from the **earlier
> 2-engine flop RTL** (Week-4 record, two 64×32 distributed-RAM stores), before
> the current three-engine SRAM configuration (`sram_g38`, 2026-12-16) landed.
> They prove the host SPI, register file, clock/reset and self-test path on
> that bitstream; they are **not** a signoff or timing claim for the current
> `sram_g38` netlist. A rebuild against the current RTL must define
> `PE_SRAM_BEHAV` for the behavioural two-port store (see the note in
> `fpga/build.tcl`; re-run Vivado to refresh the numbers). ASIC signoff
> evidence is in `docs/SRAM_VARIANT.md` /
> `docs/DRT_CONVERGENCE.md` §18.28.

The ASIC entry is unchanged; this directory is a **bench vehicle**. Two builds:

| Build | Pins | What it proves |
|---|---|---|
| **self-test** | `N18` clock, `P15` LED1, `U12` LED2 | the hardened netlist runs in a real bitstream: ID read, `IN_MAP` and `BIT_PERIOD` write/read-back |
| **full header bench** | 24 TT pins on JP1 + `N18` + `P16` | external SPI master, live UART pins |

```
fpga/
  z7010_selftest_top.v   3-pin build: on-chip host SPI, LEDs report the result
  selftest_spi.v         SPI master + checker (ID, IN_MAP, BIT_PERIOD)
  z7010_selftest.xdc     N18 / P15 / U12
  z7010_top.v            header bench top (24 TT pins)
  z7010_header.xdc       full JP1 map, real balls
  z7010_pins.csv         signal -> ball -> JP1 position
  build.tcl              vivado -mode batch -source fpga/build.tcl [-tclargs full]
  host_spi.py            PC-side host SPI driver (load/start/status)
  z7010_tb_selftest.v    iverilog check of the self-test build
  pico/                  Pico 2 W host-SPI bridge (MicroPython + wiring)
```

## Board facts (MicroPhase Z7-Lite manual)

**Reference:** [Z7-Lite Reference Manual](https://fpga-docs.microphase.cn/projects/documentation-of-microphase-fpga-board/en/latest/DEV_BOARD/Z7-LITE/Z7-Lite_Reference_Manual.html)
— the authority for every pin below. Schematic:
[Z7-Lite R11 PDF](https://github.com/MicroPhase/fpga-docs/blob/master/schematic/Z7-LITE_R11.pdf).
The earlier **A7-Lite/7020** pin material (`A7_lite.xdc`,
`A7_LITE_GPIO.xlsx`) is **not part of this repository** and does not describe
this board (see the correction below).

| Item | Value |
|---|---|
| Device | XC7Z010-1CLG400C (7010 version) |
| PL clock | `PL_CLK_50M` = **N18**, clock-capable ✔ |
| PL LEDs | `PL_LED1` = **P15**, `PL_LED2` = **U12** — **active low** |
| PL keys | `PL_KEY1` = **P16** (reset), `PL_KEY2` = `T12` (= GPIO1_17P) |
| Headers | JP1/JP2, 2×20 each, 3.3 V, 72 user I/O |
| PS UART | `PS_MIO15`/`PS_MIO14` (C8/C5) — not used by this design |

### Correction to the earlier attempt

The earlier attempt used **A7-Lite** material (`A7_lite.xdc`,
`A7_LITE_GPIO.xlsx`; not present in this tree), whose GPIO1 sits on banks
15/16 and uses `AA1`/`W21`.
A 7010-CLG400 has only banks 34/35, so Vivado rejected that map and placement
failed (`'AA1' is not a valid site or package pin name`, `Place 30-574`).
Every pin below was checked with `get_package_pins` on `xc7z010clg400-1`
(all 28 are general-purpose; `N18` is the only clock-capable one used).

## JP1 pin map used by the full build

| TT signal | Ball | JP1 | Role |
|---|---|---|---|
| `ui_in[0]` | N17 | 1 | host CS |
| `ui_in[1]` | P18 | 2 | host SCLK |
| `ui_in[2]` | R16 | 3 | host MOSI |
| `ui_in[3]` | R17 | 4 | |
| `ui_in[4]` | T16 | 5 | |
| `ui_in[5]` | U17 | 6 | |
| `ui_in[6]` | W18 | 7 | UART RX (demos) |
| `ui_in[7]` | W19 | 8 | |
| `uo_out[0]` | Y18 | 9 | host MISO |
| `uo_out[1]` | Y19 | 10 | |
| `uo_out[2]` | Y16 | 13 | |
| `uo_out[3]` | Y17 | 14 | |
| `uo_out[4]` | V17 | 15 | |
| `uo_out[5]` | V18 | 16 | |
| `uo_out[6]` | W14 | 17 | |
| `uo_out[7]` | Y14 | 18 | |
| `uio[0]` | V16 | 19 | |
| `uio[1]` | W16 | 20 | |
| `uio[2]` | T17 | 21 | |
| `uio[3]` | R18 | 22 | UART TX (demos) |
| `uio[4]` | V12 | 23 | |
| `uio[5]` | W13 | 24 | |
| `uio[6]` | T14 | 25 | |
| `uio[7]` | T15 | 26 | |

JP1 positions 11–12 are 5 V and GND, hence the jump from 10 to 13. Pair 17
(`T12`/`U12`) and `P15` are the board's key/LED, so the map stops at pair 11.

## Build

```bash
vivado -mode batch -source fpga/build.tcl                 # self-test, 3 pins
vivado -mode batch -source fpga/build.tcl -tclargs full   # 24-pin header bench
```

Reports and the bitstream land in `fpga/build/`.

### Self-test result on the board

- **LED1** (`P15`) blinks at 1 Hz → clock and configuration alive.
- **LED2** (`U12`) steady on → ID `0x50450001`, engine-0 `IN_MAP` written and
  read back `0x00002CA5`, `BIT_PERIOD` written and read back `434`
  (115200 baud at 50 MHz). **LED2 blinking** → failure; the failing stage is
  `u_selftest.stage`.

Reproduce without hardware:

```bash
iverilog -g2012 -DPE_SRAM_BEHAV -o /tmp/st.vvp src/project.v src/pe_top.v \
    src/pe_engine.v src/pe_sram_256x32.v src/pe_sync.v src/spi_slave.v \
    fpga/selftest_spi.v fpga/z7010_selftest_top.v fpga/z7010_tb_selftest.v
vvp /tmp/st.vvp          # SELFTEST PASS
```

This is a real design check: the host SPI, register file, engine write/read
path, clock and reset all have to work (the three SRAM macros are elaborated
behaviourally with `PE_SRAM_BEHAV`).

## Host SPI over the header

The host is a **Raspberry Pi Pico 2 W** running
[`pico/pico_spi_bridge.py`](pico/pico_spi_bridge.py) — a MicroPython SPI
master with a framed USB-serial protocol, so the PC side keeps one command
surface. Wiring and flashing: [`pico/README.md`](pico/README.md).

| Signal | Pico pin | JP1 | Ball |
|---|---|---|---|
| CS | GP17 | 1 | N17 |
| SCLK | GP18 | 2 | P18 |
| MOSI | GP19 | 3 | R16 |
| MISO | GP16 | 9 | Y18 |
| GND | GND | 12 or 30 | — |

```bash
pip install pyserial
python fpga/host_spi.py --transport pico --port COM5 id        # 0x50450001
python fpga/host_spi.py --transport pico --port COM5 load 0 uart_tx
python fpga/host_spi.py --transport pico --port COM5 start 0
python fpga/host_spi.py --transport pico --port COM5 status
```

`--transport ft232h` and `--transport spidev` (Raspberry Pi) are also
supported, and `--transport dry` prints the transactions without hardware.

`host_spi.py` rescales the program's `BIT_PERIOD` (stored in 60 MHz cycles) to
the board clock: `bp_fpga = round(bp_60 * clk_hz / 60e6)`, so 521 → 434 at
50 MHz. Keep host SCLK ≤ ~6 MHz (three-flop SCLK synchroniser inside).

## Fit (2-engine flop bitstream, 2026-12-13; measured on xc7z010clg400-1)

These numbers are from the committed bitstreams, built from the **earlier
2-engine flop RTL** (not the current three-engine SRAM tree); re-run Vivado
after defining `PE_SRAM_BEHAV` to refresh them.

| Resource | Self-test build | Header build | Available |
|---|---|---|---|
| Slice LUTs | 3,512 (19.95 %) | **3,431 (19.49 %)** | 17,600 |
| — of which distributed RAM | 300 | 300 | — |
| Slice Registers | 1,715 (4.87 %) | **1,589 (4.51 %)** | 35,200 |
| Block RAM tiles | 0 | 0 | 60 |
| Bonded IOB | 3 | **27** | 100 |
| WNS @ 50 MHz | +8.945 ns | **+1.276 ns** | — |
| WHS | +0.023 ns | +0.033 ns | — |

Bitstreams: `fpga/build/z7010_selftest.bit`, `fpga/build/z7010_header.bit`.

The register count confirms the important inference for that **2-engine flop
bitstream**: the two 64×32 program stores became distributed RAM, so the
5,931 ASIC flops of the Week-4 flop build collapse to ~1.6 k on the FPGA. The
7010 is not tight at all — the earlier 11–15 k LUT estimate was far too
pessimistic about LUT6 packing. (The current three-engine SRAM build uses
behavioural SRAM for FPGA elaboration; its fit has not been re-measured here.)

### Why the header build finishes at +1.276 ns and not +9

The first header build missed by −0.098 ns on a registered output
(`om1_a_reg[3] → uo_out[4]`). The report showed the cause:

```text
Data path 9.654 ns (logic 5.03 + route 4.63)
Output delay 5.000 ns
Clock path skew -5.409 ns   (N18 -> IBUF 1.49 -> BUFG 0.10 -> 1927-load tree 1.74)
20.000 - 5.000 - 5.409 - 0.035 = 9.556 ns available vs 9.654 ns needed
```

An output port cannot recover the 5.4 ns clock-tree insertion delay, so a 5 ns
output budget was 0.1 ns too generous. These header lines are slow
asynchronous protocol pins (host SPI ≤6 MHz, UART ≤115200), so the honest
numbers are: **inputs false-pathed** (they are resynchronised by 3-flop /
2-flop synchronisers inside), **outputs 2 ns** (trace + far-end setup). That
gives +1.276 ns and leaves the internal logic its full 20 ns period.

Bitstream: `fpga/build/z7010_header.bit`.

## What this is not

Not extra sign-off. The ASIC evidence chain for the current three-engine SRAM
configuration is the signed-off `sram_g38` build: RTL verification (engine
44/44, top 49/49 on Icarus and Verilator, rustdv 4/4 components, Marlin 5/5
tests, formal 4/4), routing /
DRC / XOR / LVS / antenna clear, setup and hold clean in all corners, and
precheck clean (`docs/SRAM_VARIANT.md`). This board supplies the bench
witnesses for the earlier 2-engine flop bitstream that were deferred while no
hardware existed. Rebuilding the bench bitstream from the current RTL with
`fpga/build.tcl` is the next step for SRAM-variant bench evidence.

## Tiny Tapeout ICE40UP5K breakout fit

The official Tiny Tapeout FPGA workflow (`tt_fpga.py harden`) is **not usable
for the current three-engine SRAM design** as-is:

- `tt_fpga.py harden` runs `synth_ice40` without `-DPE_SRAM_BEHAV`, so
  `pe_sram_256x32` instantiates the missing ASIC macro
  `RM_IHPSG13_2P_256x32_c2_bm_bist` and Yosys fails during hierarchy.
- With `-DPE_SRAM_BEHAV` added, Yosys maps the design to **15,069
  ICESTORM_LC** (5,280 available on iCE40UP5K = **285 %**), **12/30**
  ICESTORM_RAM blocks (40 %) and **26/39** SB_IOs (66 %). nextpnr-ice40 fails
  with `no BELs remaining to implement cell type 'ICESTORM_LC'`.

`.github/workflows/fpga.yaml` therefore runs the hardware-free Icarus
simulations of the FPGA bench cores (self-test and JTAG/AXI bench core)
instead. The Z7-Lite Vivado bitstreams, Pico host bridge and sigrok capture
scripts remain local hardware tests; they are not run on GitHub-hosted
runners.

