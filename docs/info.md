## How it works

A **microcoded protocol emulator**. Three isolated engine slices share 19
digital pins and a 4×4 byte crossbar. Each engine executes a 64-word, 32-bit
microcode program from its own program store (an IHP two-port SRAM macro in
this build) and drives one DATA/CLK/AUX pin group; UART, SPI, I²C, JTAG, SWD,
PS/2, CAN and a low-speed USB packet reflex are **programs, not fixed-function
blocks**. The RTL supplies only generic assists: line codecs (NRZ, NRZI,
Manchester transmit), bit stuffing (USB, CAN), DPLL edge re-basing and a
programmable 1–32-bit CRC (including reflected CRC-32/ISO-HDLC). A protocol
that did not exist at tape-out is loaded the same way as UART.

A host SPI slave loads the programs and configuration and provides 8-byte
TX/RX queues per engine plus 8-byte host TX/RX queues and a 4×4 route table
(`ROUTE0..3`, `BRIDGE_EN`) that moves one byte per destination per clock
between engine queues and the host. Any two endpoints connected by two routes
therefore convert protocol A to protocol B with no host in the payload path —
the emulator is also a translator.

The die also includes **edge capture** on engine 2's 64×32 SRAM: while that
engine is halted, its program store records a 64-entry ring of
`{16-bit cycle stamp, 16 pin levels}` edges for the host to dump and analyse.
See `docs/EDGE_CAPTURE.md`.

There is no non-volatile memory on the die. At every power-up the host loads
the program image, the configuration registers and the pin maps; the chip then
runs without further host involvement.

| Pin | Use |
|---|---|
| `ui_in[0..2]` | Host SPI: CS_N, SCLK, MOSI |
| `ui_in[7..3]` | Engine virtual pins 0-4 (input only) |
| `uio[7..0]` | Engine virtual pins 5-12 (bidirectional, optional open-drain) |
| `uo_out[0]` | Host SPI MISO |
| `uo_out[1]` | Host IRQ |
| `uo_out[7..2]` | Engine virtual pins 13-18 (output only) |

Bit periods are expressed in clock cycles, so the host selects them for the
board's clock. The current three-engine SRAM build (`sram_g38`, 2026-12-16)
closes timing at 60 MHz: setup WNS +2.7034 ns (slow), hold WNS +0.0378 ns
(fast), with routing, KLayout DRC/XOR, LVS and antenna checks all clear.

## How to test

1. Drive the host SPI in mode 0 with the 5-byte address-decoded transaction
   described in `docs/HOST_INTERFACE.md`.
2. Program an engine: write `PROG_ADDR`, stream 32-bit words through
   `PROG_DATA`, write `BIT_PERIOD`, `CODEC_CFG`, `IN_MAP` and `OUT_MAP`, then
   set `ENG_CTRL` to run.
3. Watch the engine pins with a logic analyser; `uo_out[1]` raises the host IRQ
   when a program requests it. `docs/MANUAL_TESTING.md` has the expected
   waveforms for UART, SPI, I²C and USB-style traffic.
4. For a no-host demonstration, preload the host TX queue, enable `BRIDGE_EN`
   and one route, and read the received bytes back from the host RX queue —
   `docs/W3_PROGRESS.md` records the SPI↔UART version of this.

The RTL is verified by cycle-exact co-simulation against a Python reference
model (`tools/golden.py`) for every engine program, by chip-top tests for the
host bus, loader, bridge and zero-host path (including UART/I²C/SPI-mode 0–3
bridging and matched vs unmatched rate tests), by a rustdv 0.3 UVM-analog
testbench on Icarus VPI, by a Marlin 0.21.1 direct-Verilator stress layer, by
four SymbiYosys formal proofs (capture, FIFO,
config/CRC, bridge/pin conflict), by Verilator lint and planted-defect mutation
suites, and by gate-level simulation of the hardened netlist. See
`verif/README.md` and `docs/VERIFICATION.md`.

## External hardware

An SPI master at 3.3 V on the host pins: an RP2040/Pico (driver in
`fpga/pico/`) or an FT232H. A logic analyser on the engine pins is enough to
read any emulated protocol. Connecting a real peer only requires wiring the
engine pins as that protocol expects; there are no fixed-function protocol
pins to work around.
