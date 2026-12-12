<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This is the **flow bring-up milestone** for a protocol emulator ASIC entry to the
Jane Street / Tiny Tapeout competition: a UART transmitter (115200 baud, 8N1)
that continuously sends an incrementing byte counter on `uo[0]`, straight from
RTL with no fixed-function protocol blocks. It proves the full path — RTL →
cocotb tests → LibreLane → CMOS5L GDS — before the programmable protocol
engine replaces this fixed-function placeholder.

## How to test

After reset release, capture `uo[0]` with a logic analyser or USB-UART adapter
at **115200 baud, 8N1** (50 MHz design clock). The chip transmits byte `0x00`,
then `0x01`, `0x02`, ... incrementing forever. Any standard serial terminal
(e.g. `python -m serial.tools.miniterm`, 115200) shows the counter scrolling.

The cocotb test decodes the stream cycle-by-cycle and asserts the byte
sequence, every data bit, and the stop bit.

## External hardware

None for this milestone. A USB-UART adapter on `uo[0]` (with the demo board's
3.3 V I/O) shows the output.
