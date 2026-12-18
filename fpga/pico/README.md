# Pico 2 W host SPI

The Pico is the SPI master that programs and drives the chip, exactly as the
competition expects. It runs a small MicroPython bridge; the PC-side driver
(`fpga/host_spi.py --transport pico`) keeps the same command surface as the
FT232H path.

```
PC ──USB serial──► Pico 2 W ──SPI mode 0──► Z7-Lite JP1
```

## Wiring

| Pico 2 W | Direction | Z7-Lite JP1 | Signal |
|---|---|---|---|
| `GP16` | in | pin 9 (`Y18`) | MISO |
| `GP17` | out | pin 1 (`N17`) | CS |
| `GP18` | out | pin 2 (`P18`) | SCLK |
| `GP19` | out | pin 3 (`R16`) | MOSI |
| `GND` | — | pin 12 or 30 | GND |

Both sides are 3.3 V. **Do not** feed the Z7-Lite from the Pico's 3V3 — power
the board from its own USB and share only GND. Optional: wire `uio[3]`
(`R18`, JP1 pin 22) to a scope or a UART adapter to watch the engine output.

## Flash the bridge

1. Flash MicroPython for the Pico 2 W (RP2350) if it is not already there.
2. Copy `fpga/pico/pico_spi_bridge.py` to the device as `main.py` (Thonny:
   File → Save as → `main.py`; or from the repository root run
   `mpremote cp fpga/pico/pico_spi_bridge.py :main.py`).
3. The Pico prints `PICO_SPI_BRIDGE v1` on boot.

Framing (handled for you by `host_spi.py`):

```
PC -> Pico : AA  cmd  d0 d1 d2 d3        one 5-byte host-SPI frame
Pico -> PC : 55  d0 d1 d2 d3             MISO bytes 1..4 (4 data bytes)
```

The response is 5 bytes (`55` + the four data bytes); the MISO byte sampled
during the command byte is discarded by the Pico firmware.

SCLK is 1 MHz: the chip resynchronises SCLK with three flops at 50 MHz, so
the practical ceiling is ~6 MHz. CS is driven as a GPIO, low for one frame,
with 20 µs setup/hold.

## Use it

```bash
pip install pyserial

python fpga/host_spi.py --transport pico --port COM5 id
# ID = 0x50450001

python fpga/host_spi.py --transport pico --port COM5 load 0 uart_tx
python fpga/host_spi.py --transport pico --port COM5 start 0
python fpga/host_spi.py --transport pico --port COM5 status
python fpga/host_spi.py --transport pico --port COM5 host-tx 0x41
```

On Linux/macOS the port is `/dev/ttyACM0` (or `tty.usbmodem…`). If `id` fails
with a framing error, the bridge is not running or another program holds the
serial port.

`host_spi.py` rescales the program's `BIT_PERIOD` from the 60 MHz ASIC
convention to the board clock (`bp_fpga = round(bp_60 * clk_hz / 60e6)`), so
`uart_tx` produces the same 115200-baud waveform it does on the chip.

## First light

1. Assemble the programs first (or run a verification script once):
   `python3 tools/asm.py programs/uart_tx.asm -o build/uart_tx` so
   `build/uart_tx.bin` / `.cfg.json` exist under `~/asic/protoemu/build/`.
2. Program the FPGA with `fpga/build/z7010_selftest.bit` first — LED1 blinks
   at 1 Hz and LED2 is steady if the bitstream's own self-test passed (this
   committed bitstream was built from the earlier 2-engine flop RTL; see
   `fpga/README.md`).
3. Then program `fpga/build/z7010_header.bit` (the 24-pin build) and use the
   Pico: `id`, `load 0 uart_tx`, `start 0`, and watch `uio[3]`.

The self-test path needs no wiring at all, which makes it the right first
check: if LED2 does not go steady, the problem is the bitstream or the board,
not the Pico.
