#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""host_spi.py — drive the protocol emulator's host SPI from a PC.

The chip speaks a 5-byte transaction: {R/W, A[6:0]} then four big-endian data
bytes (mode 0, CS framing per transaction). This script is the FPGA bench
equivalent of verif/top/harness_top.py: it loads a program and its config into
an engine, starts it, and reads status back.

Transports
  ft232h   FT232H breakout or similar (pip install pyftdi); CS is the FTDI CS0
  spidev   Raspberry Pi / Linux spidev (hardware CS per transfer)
  dry      no hardware; prints the transaction bytes (sanity check)

Clock note: programs keep BIT_PERIOD in 60 MHz cycles (the ASIC target), so
this script rescales it by clk_hz / 60e6. Nothing else in the design depends
on the clock frequency.

Examples
  python fpga/host_spi.py --transport dry id
  python fpga/host_spi.py --transport ft232h load 0 uart_tx
  python fpga/host_spi.py --transport ft232h start 0
  python fpga/host_spi.py --transport ft232h status
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ID_VALUE = 0x50450001          # pe_top register 0x00
ASIC_CLK_HZ = 60_000_000       # BIT_PERIOD unit in build/*.cfg.json

ENG_BASE = lambda eng: 0x10 + 0x10 * eng  # noqa: E731

# Engine register offsets (from src/pe_top.v)
R_IN_MAP = 0x1
R_BIT_PERIOD = 0x3
R_CODEC = 0x4
R_CRC_POLY = 0x5
R_CRC_CTRL = 0x6
R_CTRL = 0x7
R_CRC_RESID = 0x8
R_PROG_ADDR = 0xD
R_PROG_DATA = 0xE
R_OUT_MAP = 0xF

# Host registers
H_ID = 0x00
H_STATUS = 0x01
H_TX = 0x03
H_RX = 0x04
H_TX_STATUS = 0x05
H_RX_STATUS = 0x06
H_BRIDGE = 0x07
H_ROUTE0 = 0x08


# --------------------------------------------------------------- transports
class DryTransport:
    """Prints the SPI bytes instead of driving hardware."""

    def xfer(self, payload: bytes) -> bytes:
        print("  spi:", payload.hex(" "))
        return bytes(len(payload))


class Ft232hTransport:
    def __init__(self, url: str, speed_hz: int):
        from pyftdi.spi import SpiController

        self.spi = SpiController(cs_count=1)
        self.spi.configure(url)
        self.port = self.spi.get_port(cs=0, freq=speed_hz, mode=0)

    def xfer(self, payload: bytes) -> bytes:
        return bytes(self.port.exchange(payload, duplex=True))


class SpidevTransport:
    def __init__(self, device: str, speed_hz: int):
        import spidev

        self.spi = spidev.SpiDev()
        self.spi.open(*self._parse(device))
        self.spi.mode = 0
        self.spi.max_speed_hz = speed_hz

    @staticmethod
    def _parse(device: str):
        bus, cs = device.rstrip("/").split("/")[-1].split(".")
        return int(bus), int(cs)

    def xfer(self, payload: bytes) -> bytes:
        return bytes(self.spi.xfer2(list(payload)))


class PicoTransport:
    """Raspberry Pi Pico 2 W running fpga/pico/pico_spi_bridge.py.

    The Pico owns CS/SCLK/MOSI/MISO; this class only speaks the framed
    protocol over USB serial, so the command surface stays identical.
    """

    START_REQ = 0xAA
    START_RSP = 0x55

    def __init__(self, port: str, baud: int = 115200):
        import serial

        self.ser = serial.Serial(port, baud, timeout=2)
        time.sleep(0.3)
        self.ser.reset_input_buffer()

    def xfer(self, payload: bytes) -> bytes:
        if len(payload) != 5:
            raise ValueError("host SPI payload must be 5 bytes")
        self.ser.write(bytes([self.START_REQ]) + payload)
        rsp = self.ser.read(5)
        if len(rsp) != 5 or rsp[0] != self.START_RSP:
            raise IOError(
                f"pico bridge framing error (got {rsp!r}); is "
                f"pico_spi_bridge.py running and the port correct?"
            )
        return rsp[1:5]


# ------------------------------------------------------------------ protocol
class HostSpi:
    def __init__(self, transport, verbose: bool = False):
        self.t = transport
        self.verbose = verbose

    def xfer(self, cmd: int, data: int = 0, read: bool = False) -> int | None:
        first = (cmd & 0x7F) | (0x80 if read else 0)
        if read:
            payload = bytes([first, 0, 0, 0, 0])
        else:
            v = data & 0xFFFFFFFF
            payload = bytes([first]) + v.to_bytes(4, "big")
        rx = self.t.xfer(payload)
        if self.verbose:
            print(f"  cmd={cmd:#04x} rd={int(read)} tx={payload.hex(' ')} "
                  f"rx={rx.hex(' ')}")
        if read:
            return int.from_bytes(rx[1:5], "big")
        return None

    def read(self, addr: int) -> int:
        return self.xfer(addr, read=True) or 0

    def write(self, addr: int, value: int) -> None:
        self.xfer(addr, value)


# ------------------------------------------------------------------ programs
def load_program(build_dir: Path, stem: str):
    blob = (build_dir / f"{stem}.bin").read_bytes()
    words = [int.from_bytes(blob[i:i + 4], "big")
             for i in range(0, len(blob), 4)]
    cfg = json.loads((build_dir / f"{stem}.cfg.json").read_text())
    return words, cfg


def in_map(cfg):
    return (((cfg["map"]["AIN"] & 0x1F) << 10) |
            ((cfg["map"]["CIN"] & 0x1F) << 5) |
            (cfg["map"]["DIN"] & 0x1F))


def out_map(cfg):
    return (((cfg["map"]["AUX"] & 0x1F) << 10) |
            ((cfg["map"]["CLK"] & 0x1F) << 5) |
            (cfg["map"]["DATA"] & 0x1F))


def scaled_bit_period(bp60: int, clk_hz: int) -> int:
    """BIT_PERIOD is in 60 MHz cycles; hold the wall-clock duration."""
    return max(1, int(round(bp60 * clk_hz / ASIC_CLK_HZ)))


def cmd_load(h: HostSpi, args, clk_hz: int) -> int:
    words, cfg = load_program(Path(args.build), args.stem)
    base = ENG_BASE(args.engine)
    bp = scaled_bit_period(args.bit_period or cfg["bit_period"], clk_hz)
    print(f"engine {args.engine}: {len(words)} words, bit_period "
          f"{cfg['bit_period']} (60 MHz) -> {bp} ({clk_hz/1e6:.1f} MHz)")

    h.write(base + R_CTRL, 0)          # stop
    h.write(base + R_PROG_ADDR, 0)     # reset the write pointer
    for w in words:
        h.write(base + R_PROG_DATA, w)
    h.write(base + R_IN_MAP, in_map(cfg))
    h.write(base + R_BIT_PERIOD, bp)
    h.write(base + R_CODEC, cfg.get("codec", 0))
    h.write(base + R_CRC_POLY, cfg.get("crc_poly", 0))
    h.write(base + R_CRC_CTRL, cfg.get("crc_ctrl", 0))
    h.write(base + R_CRC_RESID, cfg.get("crc_resid", 0))
    h.write(base + R_OUT_MAP, out_map(cfg))
    print("loaded; run `start %d` to execute" % args.engine)
    return 0


def cmd_status(h: HostSpi, args) -> int:
    st = h.read(H_STATUS)
    print(f"host status 0x{st:08x}")
    print(f"  host_irq={st & 1}              host_tx_pending={(st >> 1) & 1}")
    print(f"  host_rx_pending={(st >> 2) & 1} bridge_active={(st >> 3) & 1}")
    print(f"  run0={(st >> 4) & 1} run1={(st >> 5) & 1} run2={(st >> 6) & 1} "
          f"pin_conflict={(st >> 7) & 1}")
    for eng in range(3):
        b = ENG_BASE(eng)
        print(f"  engine {eng}: in_map=0x{h.read(b + R_IN_MAP):04x} "
              f"out_map=0x{h.read(b + R_OUT_MAP):04x} "
              f"bit_period={h.read(b + R_BIT_PERIOD)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--transport", default="dry",
                    choices=["dry", "ft232h", "spidev", "pico"])
    ap.add_argument("--url", default="ftdi://ftdi:232h/1", help="pyftdi URL")
    ap.add_argument("--device", default="/dev/spidev0.0", help="spidev device")
    ap.add_argument("--port", default="COM5",
                    help="serial port of the Pico bridge (pico transport)")
    ap.add_argument("--baud", type=int, default=115200,
                    help="USB serial baud of the Pico bridge")
    ap.add_argument("--speed-hz", type=int, default=1_000_000,
                    help="host SCLK (<=6 MHz: the slave needs 4 clk edges/bit)")
    ap.add_argument("--clk-hz", type=int, default=50_000_000,
                    help="FPGA clock; rescales BIT_PERIOD from the 60 MHz cfg")
    ap.add_argument("--build", default="build", help="directory with .bin/.cfg.json")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("id")
    p = sub.add_parser("read")
    p.add_argument("addr", type=lambda s: int(s, 0))
    p = sub.add_parser("write")
    p.add_argument("addr", type=lambda s: int(s, 0))
    p.add_argument("value", type=lambda s: int(s, 0))
    p = sub.add_parser("load")
    p.add_argument("engine", type=int)
    p.add_argument("stem")
    p.add_argument("--bit-period", type=lambda s: int(s, 0), default=None)
    p = sub.add_parser("start")
    p.add_argument("engine", type=int)
    p = sub.add_parser("stop")
    p.add_argument("engine", type=int)
    sub.add_parser("status")
    p = sub.add_parser("host-tx")
    p.add_argument("byte", type=lambda s: int(s, 0))
    sub.add_parser("host-rx")
    p = sub.add_parser("bridge")
    p.add_argument("enable", type=lambda s: int(s, 0))
    p = sub.add_parser("route")
    p.add_argument("index", type=int, choices=[0, 1, 2, 3])
    p.add_argument("value", type=lambda s: int(s, 0))

    args = ap.parse_args(argv)

    if args.transport == "dry":
        transport = DryTransport()
    elif args.transport == "ft232h":
        transport = Ft232hTransport(args.url, args.speed_hz)
    elif args.transport == "pico":
        transport = PicoTransport(args.port, args.baud)
    else:
        transport = SpidevTransport(args.device, args.speed_hz)

    h = HostSpi(transport, verbose=args.verbose)

    if args.cmd == "id":
        v = h.read(H_ID)
        print(f"ID = 0x{v:08x}")
        if args.transport == "dry":
            print("(dry run: no hardware, value is meaningless)")
            return 0
        if v != ID_VALUE:
            print(f"expected 0x{ID_VALUE:08x} — check wiring, CS/SCLK/MOSI "
                  f"and that the bitstream is loaded", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "read":
        print(f"[0x{args.addr:02x}] = 0x{h.read(args.addr):08x}")
        return 0
    if args.cmd == "write":
        h.write(args.addr, args.value)
        print(f"[0x{args.addr:02x}] <- 0x{args.value:08x}")
        return 0
    if args.cmd == "load":
        return cmd_load(h, args, args.clk_hz)
    if args.cmd == "start":
        h.write(ENG_BASE(args.engine) + R_CTRL, 0x0001)
        print(f"engine {args.engine} started")
        return 0
    if args.cmd == "stop":
        h.write(ENG_BASE(args.engine) + R_CTRL, 0x0000)
        print(f"engine {args.engine} stopped")
        return 0
    if args.cmd == "status":
        return cmd_status(h, args)
    if args.cmd == "host-tx":
        h.write(H_TX, args.byte & 0xFF)
        print(f"host TX <- 0x{args.byte:02x}")
        return 0
    if args.cmd == "host-rx":
        print(f"host RX = 0x{h.read(H_RX) & 0xFF:02x}")
        return 0
    if args.cmd == "bridge":
        h.write(H_BRIDGE, args.enable & 0xFF)
        print(f"bridge enable <- {args.enable & 0xFF}")
        return 0
    if args.cmd == "route":
        h.write(H_ROUTE0 + args.index, args.value)
        print(f"route{args.index} <- 0x{args.value:02x}")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
