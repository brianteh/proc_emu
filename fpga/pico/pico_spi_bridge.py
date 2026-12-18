# pico_spi_bridge.py — Raspberry Pi Pico 2 W as the host SPI master.
#
# Copy to the Pico as `main.py` (or run it from Thonny). The Pico exposes a
# tiny framed protocol over USB serial so the PC-side driver stays the single
# command surface:
#
#   PC -> Pico : 0xAA  cmd  d0 d1 d2 d3        (6 bytes: one 5-byte SPI frame)
#   Pico -> PC : 0x55  d0 d1 d2 d3             (4 bytes read back on MISO)
#
# The 5-byte SPI transaction, CS framing and mode 0 come from the chip:
#   byte 0     {R/W, A[6:0]}    R/W=1 read
#   bytes 1..4 32-bit data, big-endian (write) or read data
#
# Wiring (Pico 2 W -> Z7-Lite JP1), 3.3 V logic on both sides:
#   GP16 (SPI0 RX / MISO) <- Y18  JP1 pin 9
#   GP17 (CS, active low) -> N17  JP1 pin 1   (or any free GP pin)
#   GP18 (SPI0 SCK)       -> P18  JP1 pin 2
#   GP19 (SPI0 TX / MOSI) -> R16  JP1 pin 3
#   GND                   -- GND  JP1 pin 12 or 30
# Power the Z7-Lite from its own USB; only GND is shared.
#
# SCLK is 1 MHz: the chip resynchronises SCLK with three flops at 50 MHz, so
# the practical ceiling is ~6 MHz.

import sys

import machine
import select
import time

SCK_PIN = 18
MOSI_PIN = 19
MISO_PIN = 16
CS_PIN = 17
SCLK_HZ = 1_000_000

spi = machine.SPI(
    0,
    baudrate=SCLK_HZ,
    polarity=0,
    phase=0,
    sck=machine.Pin(SCK_PIN),
    mosi=machine.Pin(MOSI_PIN),
    miso=machine.Pin(MISO_PIN),
)
cs = machine.Pin(CS_PIN, machine.Pin.OUT, value=1)

START_REQ = 0xAA
START_RSP = 0x55


def transfer(payload):
    """One 5-byte host-SPI transaction; returns the 5 bytes seen on MISO."""
    rx = bytearray(5)
    cs.value(0)
    time.sleep_us(20)          # CS setup before the first SCLK edge
    spi.write_readinto(payload, rx)
    time.sleep_us(20)
    cs.value(1)                # CS high: the slave needs this between frames
    return rx


def main():
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)
    print("PICO_SPI_BRIDGE v1")

    buf = bytearray()
    while True:
        if not poll.poll(50):
            continue
        ch = sys.stdin.read(1)
        if not ch:
            continue
        b = ord(ch)

        if not buf:
            if b == START_REQ:
                buf.append(b)
            continue

        buf.append(b)
        if len(buf) < 6:
            continue

        rx = transfer(bytes(buf[1:6]))
        out = bytes([START_RSP]) + bytes(rx[1:5])
        sys.stdout.write(out)
        try:
            sys.stdout.flush()
        except AttributeError:
            pass
        buf = bytearray()


main()
