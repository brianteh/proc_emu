# FPGA bench — MicroPhase A7-Lite (XC7Z010)

The ASIC entry is unchanged; this directory is a **bench vehicle** so the
design can be exercised with real pins before silicon arrives. It runs the
same `tt_um_protoemu` that passed precheck, at the board's 50 MHz oscillator.

```
fpga/
  a7lite_top.v      board top: reset synchroniser, tri-state uio, heartbeat
  a7lite_7010.xdc   real pins from fpga_board/7010/A7_LITE_GPIO.xlsx
  build.tcl         vivado -mode batch -source fpga/build.tcl
  host_spi.py       PC-side host SPI driver (load/start/status)
```

## Board facts this port relies on

| Item | Value | Source |
|---|---|---|
| Clock | 50 MHz on `J19`, LVCMOS33 | `A7_lite.xdc` |
| Reset key | `KEY1` = `AA1`, active-low | `A7_lite.xdc` |
| LED | `LED1` = `M18` | `A7_lite.xdc` |
| I/O headers | GPIO1/GPIO2, bank voltage via `VCCIO_A` (pin 41) | `A7_LITE_GPIO.xlsx` |
| Device | `xc7z010clg400-1` | A7-Lite product page |

**Set the `VCCIO_A` jumper to 3.3 V** before wiring anything to GPIO1.

## Pin map (GPIO1 header)

| TT signal | Pin | Header | Role in the demo |
|---|---|---|---|
| `ui_in[0]` | F13 | GPIO1_0P | host CS |
| `ui_in[1]` | F14 | GPIO1_0N | host SCLK |
| `ui_in[2]` | E13 | GPIO1_1P | host MOSI |
| `ui_in[3]` | E14 | GPIO1_1N | |
| `ui_in[4]` | D14 | GPIO1_2P | |
| `ui_in[5]` | D15 | GPIO1_2N | |
| `ui_in[6]` | E16 | GPIO1_3P | UART RX (vpin 3 in the demos) |
| `ui_in[7]` | D16 | GPIO1_3N | |
| `uo_out[0]` | D17 | GPIO1_4P | host MISO |
| `uo_out[1]` | C17 | GPIO1_4N | |
| `uo_out[2]` | C13 | GPIO1_5P | |
| `uo_out[3]` | B13 | GPIO1_5N | |
| `uo_out[4]` | A13 | GPIO1_6P | |
| `uo_out[5]` | A14 | GPIO1_6N | |
| `uo_out[6]` | C14 | GPIO1_7P | |
| `uo_out[7]` | C15 | GPIO1_7N | |
| `uio[0]` | A15 | GPIO1_8P | |
| `uio[1]` | A16 | GPIO1_8N | |
| `uio[2]` | B15 | GPIO1_9P | |
| `uio[3]` | B16 | GPIO1_9N | UART TX (vpin 8 in the demos) |
| `uio[4]` | F16 | GPIO1_10P | |
| `uio[5]` | E17 | GPIO1_10N | |
| `uio[6]` | A18 | GPIO1_11P | |
| `uio[7]` | A19 | GPIO1_11N | |

Header positions 11–12 (5 V, GND) and 29–30 (3.3 V, GND) are power and are
skipped. `GND` must be common between the board and whatever drives host SPI.

## Build

```bash
vivado -mode batch -source fpga/build.tcl
# fpga/build/a7lite_top.bit, utilization.rpt, timing.rpt
```

Program the device with Vivado Hardware Manager (or `program_hw_devices`).
`LED1` blinks at 1 Hz when the bitstream is running — that is your clock
sanity check before any wiring.

Expected utilisation on the 7010 (from the synthesised cell histogram:
18,902 two-input gates, 6,139 muxes, 5,931 flops):

| Resource | Estimate | XC7Z010 | Notes |
|---|---|---|---|
| LUTs | 11–15 k | 17,600 | 63–85%; `build.tcl` prints the real number |
| FFs | 5.9 k (1.8 k if stores infer as LUTRAM) | 35,200 | |
| BRAM | 0 | 60 | program stores are distributed RAM |

If Vivado reports >85% LUTs, the ranked levers are: let the stores infer as
LUTRAM (automatic), drop to one engine, shorten the store to 40 words, or move
a store to BRAM (needs the W3 F27 registered-fetch change).

## Host SPI

The chip's host interface is SPI mode 0, 5 bytes per transaction:
`{R/W | A[6:0]}` then four big-endian data bytes; a read returns the value on
the four trailing bytes.

```bash
python fpga/host_spi.py --transport dry id            # print the bytes only
python fpga/host_spi.py --transport ft232h id         # expect 0x50450001
python fpga/host_spi.py --transport ft232h load 0 uart_tx
python fpga/host_spi.py --transport ft232h start 0
python fpga/host_spi.py --transport ft232h status
```

`ft232h` needs `pip install pyftdi`; `spidev` is for a Raspberry Pi as the
host. Keep `--speed-hz` at or below ~6 MHz: the slave resynchronises SCLK with
3 flops at 50 MHz, so 1 MHz (the default) is comfortable.

### Clock and `BIT_PERIOD`

The programs in `build/` carry `bit_period` in **60 MHz cycles** because that
is the ASIC target. The FPGA runs at 50 MHz, and a UART bit must stay the same
wall-clock time, so the loader rescales the value:

```text
bit_period_fpga = round(bit_period_60 * clk_hz / 60e6)
```

`host_spi.py` does this automatically (`--clk-hz`, default 50 MHz). Program
timers that are expressed as `IMM × BIT_PERIOD` scale with it, so relative
protocol timing is preserved unchanged.

### Wiring host SPI

| Signal | Board pin | FT232H / Pi |
|---|---|---|
| CS | F13 | CS0 / CE0 |
| SCLK | F14 | SCK |
| MOSI | E13 | MOSI |
| MISO | D17 | MISO |
| GND | any GND | GND |

Do not power the board from the FT232H; the A7-Lite has its own supply.

## First bring-up order

1. Program the bitstream, confirm the 1 Hz heartbeat on `LED1`.
2. `host_spi.py id` → `0x50450001`. Nothing else works until this passes; it
   proves CS/SCLK/MOSI and MISO are wired correctly.
3. `load 0 uart_tx`, then `start 0`, and watch `uio[3]` (B16) for the UART
   frame at the program's baud.
4. Loop `uio[3]` back to `ui_in[6]` (E16) and load `uart_rx` on engine 1 with
   `ROUTE` registers if you want the on-chip bridge witness.

## What this is not

It is not extra sign-off. The ASIC evidence chain remains RTL 5/5 on Icarus
and Verilator, the harden with routing and three-corner STA clean, Netgen LVS,
gate-level sim 5/5 and precheck 10/10. This board only supplies the bench
witnesses that were listed as deferred while no hardware existed.
