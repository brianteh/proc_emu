# SPDX-License-Identifier: Apache-2.0
"""
harness_top.py — cocotb harness for the chip top (pe_top).

The top has real chip pins: the host SPI owns ui_in[2:0] and uo_out[1:0],
the engines own ui_in[7:3] / uio[7:0] / uo_out[7:2]. The harness drives
pins at the falling edge and samples after ReadOnly, matching the engine
bench discipline.

Host SPI protocol (5 bytes): {R/W, A[6:0]}, then four big-endian data
bytes. SCLK is held 4 clk cycles high and 4 low, well inside the slave's
3-flop synchronizer.
"""

import json
import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"


def load_program(stem):
    # The .bin holds exactly the assembled words; the .hex is padded to a
    # 16-word boundary for $readmemh and must not be written past PROG_DEPTH.
    blob = (BUILD / f"{stem}.bin").read_bytes()
    words = [int.from_bytes(blob[i:i + 4], "big")
             for i in range(0, len(blob), 4)]
    cfg = json.loads((BUILD / f"{stem}.cfg.json").read_text())
    return words, cfg


class HostPins:
    """The three host SPI pins, held between steps."""
    def __init__(self):
        self.cs = 1
        self.sclk = 0
        self.mosi = 0

    def ui(self, ext_in):
        return ((self.cs & 1) | ((self.sclk & 1) << 1) |
                ((self.mosi & 1) << 2) | ((ext_in & 0x1F) << 3))


class TopSim:
    def __init__(self, dut):
        self.dut = dut
        self.host = HostPins()
        self.cycle = 0
        self.uo = 0
        self.uio_out = 0
        self.uio_oe = 0
        # UART TX is vpin 8 = uio[3] for the demo programs
        self.uart_log = []
        # Called after every step with the sim, so a wire peer can observe
        # the pins even while a host SPI transfer is running.
        self.on_step = None

    async def step(self, ext_in=0, ext_uio=0, loopback=False):
        d = self.dut
        await FallingEdge(d.clk)
        if loopback:
            # vpin 3 (ui_in[6]) follows vpin 8 (uio[3]) when driven
            lvl = ((self.uio_out >> 3) & 1) if ((self.uio_oe >> 3) & 1) else 1
            ext_in = (ext_in & ~0x08) | (lvl << 3)
        d.ui_in.value = self.host.ui(ext_in)
        d.uio_in.value = ext_uio
        await RisingEdge(d.clk)
        await ReadOnly()
        self.uo = int(d.uo_out.value)
        self.uio_out = int(d.uio_out.value)
        self.uio_oe = int(d.uio_oe.value)
        self.cycle += 1
        lvl = ((self.uio_out >> 3) & 1) if ((self.uio_oe >> 3) & 1) else 1
        self.uart_log.append((self.cycle, lvl))
        if self.on_step is not None:
            self.on_step(self)


async def spi_xfer(sim, cmd, data=None, read=False,
                   ext_in=0, ext_uio=0, loopback=False):
    """One 5-byte host transaction. Returns the 32-bit read value."""
    h = sim.host
    # make sure the CS synchronizer has seen the idle-high level, so the
    # following low is a real falling edge
    h.cs = 1
    h.sclk = 0
    h.mosi = 0
    for _ in range(4):
        await sim.step(ext_in, ext_uio, loopback)
    h.cs = 0
    h.sclk = 0
    h.mosi = 0
    for _ in range(4):
        await sim.step(ext_in, ext_uio, loopback)

    payload = [((cmd & 0x7F) | (0x80 if read else 0)) & 0xFF]
    if read:
        payload += [0, 0, 0, 0]
    else:
        v = (data or 0) & 0xFFFFFFFF
        payload += [(v >> 24) & 0xFF, (v >> 16) & 0xFF,
                    (v >> 8) & 0xFF, v & 0xFF]

    miso = 0
    for bi, b in enumerate(payload):
        for i in range(7, -1, -1):
            h.mosi = (b >> i) & 1
            h.sclk = 0
            for _ in range(4):
                await sim.step(ext_in, ext_uio, loopback)
            h.sclk = 1
            bit = 0
            for k in range(4):
                await sim.step(ext_in, ext_uio, loopback)
                if k == 1:
                    bit = sim.uo & 1
            if os.environ.get("TOP_DEBUG"):
                print(f"[spi] bi={bi} bit={i} cmd={cmd:#04x} "
                      f"st={int(sim.dut.dut.u_spi.state.value)} "
                      f"bc={int(sim.dut.dut.u_spi.bit_cnt.value)} "
                      f"addr={int(sim.dut.dut.u_spi.addr.value)} "
                      f"rds={int(sim.dut.dut.u_spi.rd_sh.value):08x} "
                      f"rd={int(sim.dut.dut.u_spi.rd.value)} m={bit}")
            if bi >= 1:
                miso = ((miso << 1) | bit) & 0xFFFFFFFF

    h.cs = 1
    h.sclk = 0
    h.mosi = 0
    for _ in range(4):
        await sim.step(ext_in, ext_uio, loopback)
    return miso if read else None


async def bring_up(dut):
    """Reset the DUT and hand back a TopSim on the falling edge."""
    clock = Clock(dut.clk, 10, unit="ns")
    cocotb.start_soon(clock.start())
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    for _ in range(6):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)
    return TopSim(dut)


def in_map(cfg):
    return (((cfg["map"]["AIN"] & 0x1F) << 10) |
            ((cfg["map"]["CIN"] & 0x1F) << 5) |
            (cfg["map"]["DIN"] & 0x1F))


def out_map(cfg):
    return (((cfg["map"]["AUX"] & 0x1F) << 10) |
            ((cfg["map"]["CLK"] & 0x1F) << 5) |
            (cfg["map"]["DATA"] & 0x1F))


async def load_engine(sim, eng, stem, bp=None, ext_in=0, ext_uio=0, maps=None,
                      apply_pin_class=True):
    """Load program + config for one engine through the host SPI.
    `maps` overrides the program's pin map (e.g. to give each engine
    distinct vpins at the chip top).

    `apply_pin_class` writes the open-drain class the program declares
    (`.pin_class <mask>` in cfg.json) into the global PIN_CLASS register 0x0C.
    It is a READ-MODIFY-WRITE, so two engines declaring different vpins
    compose instead of the second clobbering the first. Pass False only when
    a test deliberately wants the class unwritten (e.g. the 1-Wire case that
    proves a push-pull release fights the bus)."""
    words, cfg = load_program(stem)
    if maps:
        cfg["map"] = {**cfg["map"], **maps}
    base = 0x10 + 0x10 * eng

    await spi_xfer(sim, base + 0xD, 0, ext_in=ext_in, ext_uio=ext_uio)
    for w in words:
        await spi_xfer(sim, base + 0xE, w, ext_in=ext_in, ext_uio=ext_uio)

    await spi_xfer(sim, base + 0x1, in_map(cfg), ext_in=ext_in,
                   ext_uio=ext_uio)
    await spi_xfer(sim, base + 0x3, bp if bp is not None
                   else cfg["bit_period"], ext_in=ext_in, ext_uio=ext_uio)
    await spi_xfer(sim, base + 0x4, cfg.get("codec", 0), ext_in=ext_in,
                   ext_uio=ext_uio)
    await spi_xfer(sim, base + 0x5, cfg.get("crc_poly", 0), ext_in=ext_in,
                   ext_uio=ext_uio)
    await spi_xfer(sim, base + 0x6, cfg.get("crc_ctrl", 0), ext_in=ext_in,
                   ext_uio=ext_uio)
    await spi_xfer(sim, base + 0x8, cfg.get("crc_resid", 0), ext_in=ext_in,
                   ext_uio=ext_uio)
    await spi_xfer(sim, base + 0xF, out_map(cfg), ext_in=ext_in,
                   ext_uio=ext_uio)
    # The class is a register no instruction can write, so a program can only
    # state the requirement; applying it is the loader's job. OR-ing keeps two
    # engines' declarations composable.
    pin_class = cfg.get("pin_class", 0)
    if apply_pin_class and pin_class:
        cur = await spi_xfer(sim, 0xC, read=True, ext_in=ext_in,
                            ext_uio=ext_uio)
        await spi_xfer(sim, 0xC, (cur | pin_class) & 0x7FFFF, ext_in=ext_in,
                       ext_uio=ext_uio)
    return words, cfg


async def start_engine(sim, eng, ext_in=0, ext_uio=0, loopback=False):
    base = 0x10 + 0x10 * eng
    await spi_xfer(sim, base + 0x7, 0x0001, ext_in=ext_in,
                   ext_uio=ext_uio, loopback=loopback)
