# SPDX-License-Identifier: Apache-2.0
"""
harness.py — the shared co-simulation harness for the protocol engine.

Driving discipline (critical, see docs/W2_PROGRESS.md F5): all DUT inputs
are written from the FALLING edge context and take effect at the following
rising edge; outputs are read after RisingEdge + ReadOnly (reads in the
rising-edge context see pre-NBA values on Icarus+VPI).

The golden model must be fed what pe_sync delivers to the engine: with the
falling-edge write discipline and the empirically calibrated sync (F5),
the engine at rise m consumes raw_(m-2) with edges against raw_(m-3).

Every test built on this harness asserts, cycle for cycle, that the RTL
and the golden model agree on every drive bit, FIFO count, PC, state,
ISR/OSR, CRC and sticky flag — and then adds a check that trusts NEITHER
of them (a wire decode or a behavioural peer), per the F9 rule.
"""

import json
import os
from pathlib import Path

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

from golden import EngineModel

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"

VPIN_NONE = 31


def load_program(stem):
    words = []
    for line in (BUILD / f"{stem}.hex").read_text().split():
        words.append(int(line, 16))
    cfg = json.loads((BUILD / f"{stem}.cfg.json").read_text())
    return words, cfg


class WireWorld:
    """The raw virtual-pin bus, replicating pe_sync in Python.

    Push-pull pins: engine drive beats external stimulus beats pull-up.
    Open-drain pins: wired-AND of the engine's low-drive and every
    external pulldown, else the pull-up."""

    def __init__(self, dut):
        self.dut = dut
        self.ext = 0            # external stimulus bitmask (push-pull pins)
        self.pull_ups = 0        # vpins that idle high when released
        self.od_mask = 0         # vpins wired as open-drain (wired-AND)
        self.pull_downs = 0      # external pulldown mask (bus peers)
        self.hist = [0, 0, 0, 0]  # raw_(m-1), raw_(m-2), raw_(m-3), raw_(m-4)
        self.cur_drv = {"data": (0, 0), "clk": (0, 0), "aux": (0, 0)}
        self.maps = {"DATA": VPIN_NONE, "CLK": VPIN_NONE, "AUX": VPIN_NONE}

    def set_maps(self, cfg):
        self.maps.update({k: v for k, v in cfg["map"].items()
                          if k in ("DATA", "CLK", "AUX")})

    def slot_for(self, vp):
        """Which drive slot (if any) maps to this vpin, and its drive."""
        for slot, key in (("data", "DATA"), ("clk", "CLK"), ("aux", "AUX")):
            if self.maps[key] == vp:
                return self.cur_drv[slot]
        return None

    def compute_raw(self):
        raw = 0
        for vp in range(19):
            drv = self.slot_for(vp)
            if (self.od_mask >> vp) & 1:
                eng_low = drv is not None and drv[1] and drv[0] == 0
                ext_low = (self.pull_downs >> vp) & 1
                bit = 0 if (eng_low or ext_low) else 1
            else:
                driven = drv[0] if (drv is not None and drv[1]) else None
                if driven is not None:
                    bit = driven
                elif (self.ext >> vp) & 1:
                    bit = 1
                elif (self.pull_ups >> vp) & 1:
                    bit = 1
                else:
                    bit = 0
            raw |= bit << vp
        return raw

    def synced(self):
        """Engine inputs for the posedge that ends the CURRENT cycle:
        empirically calibrated pe_sync replica (F5) — the engine at rise
        m consumes raw_(m-2), edges against raw_(m-3)."""
        level = self.hist[1]
        rise = self.hist[1] & ~self.hist[2]
        fall = ~self.hist[1] & self.hist[2] & 0x7FFFF
        return level, rise, fall

    def advance_history(self, raw_now):
        self.hist = [raw_now, self.hist[0], self.hist[1], self.hist[2]]


def _rd(sig, name):
    try:
        return int(sig.value)
    except ValueError:
        import cocotb.utils as _cu
        raise AssertionError(
            f"X/Z on RTL signal {name} at t={_cu.get_sim_time()}: {sig.value}")


def read_rtl(dut):
    return {
        "data": (_rd(dut.drv_data_lvl, "drv_data_lvl"), _rd(dut.drv_data_oe, "drv_data_oe")),
        "clk": (_rd(dut.drv_clk_lvl, "drv_clk_lvl"), _rd(dut.drv_clk_oe, "drv_clk_oe")),
        "aux": (_rd(dut.drv_aux_lvl, "drv_aux_lvl"), _rd(dut.drv_aux_oe, "drv_aux_oe")),
        "running": _rd(dut.running, "running"),
        "tx_count": _rd(dut.tx_count, "tx_count"),
        "rx_count": _rd(dut.rx_count, "rx_count"),
        "sticky_timeout": _rd(dut.sticky_timeout, "sticky_timeout"),
        "sticky_rxovr": _rd(dut.sticky_rxovr, "sticky_rxovr"),
        "sticky_config": _rd(dut.sticky_config, "sticky_config"),
        "irq": _rd(dut.irq, "irq"),
        # internal state, compared to catch flow divergence early
        "pc": _rd(dut.dut.pc, "pc"),
        "state": _rd(dut.dut.state, "state"),
        "bit_dly": _rd(dut.dut.bit_dly, "bit_dly"),
        "bit_cnt": _rd(dut.dut.bit_cnt, "bit_cnt"),
        "second_half": _rd(dut.dut.second_half, "second_half"),
        "isr": _rd(dut.dut.isr, "isr") & 0xFFFFFFFF,
        "osr": _rd(dut.dut.osr, "osr") & 0xFFFFFFFF,
        # 2b state
        "sticky_stuff": _rd(dut.sticky_stuff, "sticky_stuff"),
        "sticky_crcerr": _rd(dut.sticky_crcerr, "sticky_crcerr"),
        "crc": _rd(dut.dut.crc, "crc") & 0xFFFFFFFF,
    }


def compare(rtl, g, cycle):
    gout = g.outputs()
    checks = [
        ("data", rtl["data"] == gout["data"]),
        ("clk", rtl["clk"] == gout["clk"]),
        ("aux", rtl["aux"] == gout["aux"]),
        ("running", rtl["running"] == int(gout["running"])),
        ("tx_count", rtl["tx_count"] == gout["tx_count"]),
        ("rx_count", rtl["rx_count"] == gout["rx_count"]),
        ("sticky_timeout", rtl["sticky_timeout"] == int(gout["sticky_timeout"])),
        ("sticky_rxovr", rtl["sticky_rxovr"] == int(gout["sticky_rxovr"])),
        ("sticky_config", rtl["sticky_config"] == int(gout["sticky_config"])),
        ("irq", rtl["irq"] == int(gout["irq"])),
        ("pc", rtl["pc"] == gout["pc"]),
        ("state", rtl["state"] == gout["state"]),
        ("isr", rtl["isr"] == (gout["isr"] & 0xFFFFFFFF)),
        ("osr", rtl["osr"] == (gout["osr"] & 0xFFFFFFFF)),
        ("sticky_stuff", rtl["sticky_stuff"] == int(gout["sticky_stuff"])),
        ("sticky_crcerr", rtl["sticky_crcerr"] == int(gout["sticky_crcerr"])),
        ("crc", rtl["crc"] == gout["crc"]),
    ]
    for name, ok in checks:
        if not ok:
            raise AssertionError(
                f"cycle {cycle}: RTL/golden mismatch on {name}: "
                f"rtl={rtl[name]} golden={gout[name]}"
            )


async def cfg_write(dut, waddr, wdata):
    """One config write, sampled at the next rising edge."""
    await FallingEdge(dut.clk)
    dut.cfg_wr.value = 1
    dut.cfg_waddr.value = waddr
    dut.cfg_wdata.value = wdata
    await RisingEdge(dut.clk)
    dut.cfg_wr.value = 0


async def load_and_start(dut, stem, model_bp, codec_override=None):
    words, cfg = load_program(stem)
    codec_val = cfg.get("codec", 0) if codec_override is None else codec_override

    # reset
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    for _ in range(5):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    # program
    for i, w in enumerate(words):
        await FallingEdge(dut.clk)
        dut.prog_wr.value = 1
        dut.prog_waddr.value = i
        dut.prog_wdata.value = w
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.prog_wr.value = 0
    await RisingEdge(dut.clk)

    # config: input map + codec + crc + (scaled) bit period
    in_map = ((cfg["map"]["AIN"] & 0x1F) << 10) | ((cfg["map"]["CIN"] & 0x1F) << 5) \
        | (cfg["map"]["DIN"] & 0x1F)
    await cfg_write(dut, 0x1, in_map)
    poly = cfg.get("crc_poly", 0) & 0xFFFFFFFF
    resid = cfg.get("crc_resid", 0) & 0xFFFFFFFF
    await cfg_write(dut, 0x4, codec_val)
    await cfg_write(dut, 0x5, poly & 0xFFFF)
    await cfg_write(dut, 0x6, cfg.get("crc_ctrl", 0))
    await cfg_write(dut, 0x8, resid & 0xFFFF)
    await cfg_write(dut, 0x0, (((resid >> 16) & 0xFFFF) << 16) | ((poly >> 16) & 0xFFFF))
    await cfg_write(dut, 0x3, model_bp)

    model = EngineModel(
        prog=words,
        bit_period=model_bp,
        in_map={"DIN": cfg["map"]["DIN"], "CIN": cfg["map"]["CIN"],
                "AIN": cfg["map"]["AIN"]},
        prog_depth=len(words),
        codec=codec_val,
        crc_poly=poly,
        crc_ctrl=cfg.get("crc_ctrl", 0),
        crc_resid=resid,
    )
    return words, cfg, model


async def host_tx_push(dut, model, byte):
    """Preload one TX byte (engine stopped): both FIFOs see it alike."""
    model.push_tx(byte)
    await FallingEdge(dut.clk)
    dut.tx_push.value = 1
    dut.tx_byte.value = byte
    await RisingEdge(dut.clk)
    dut.tx_push.value = 0


async def engine_start(dut, model):
    """ENG_CTRL start write; running is set at the awaited rising edge, so
    both the RTL core and the golden model execute from the NEXT edge on."""
    await cfg_write(dut, 0x7, 0x0001)
    model.start()


class CoSim:
    """Drives one cycle: (falling edge) raw pins + host signals ->
    (rising edge) compare RTL against golden."""

    def __init__(self, dut, world, model):
        self.dut = dut
        self.world = world
        self.model = model
        self.cycle = 0
        self.tx_pin_log = []      # (cycle, level) on the DATA vpin
        self.clk_pin_log = []     # (cycle, level) on the CLK vpin (pair mode)
        self._aligned = False

    async def step(self, ext=0, tx_push=False, tx_byte=0, rx_pop=False):
        d = self.dut
        w = self.world

        if not self._aligned:
            # Park 1 ps after a falling edge. From here the loop advances in
            # absolute time, so a clock edge can never be missed (cocotb edge
            # triggers occasionally register late on Icarus and skip a cycle,
            # which desynchronised the golden model from the RTL).
            await FallingEdge(d.clk)
            await Timer(1, unit="ps")
            self._aligned = True
        else:
            # 1 ps after the rise -> 1 ps after the next fall (drives settle
            # 5 ns before the rising edge that consumes them).
            await Timer(5, unit="ns")
        if self.cycle < int(os.environ.get("PE_DEBUG", "0")):
            import cocotb.utils as _cu
            print(f"[dbg c{self.cycle} pre t={_cu.get_sim_time('ns')}] "
                  f"run={int(d.dut.running.value)} "
                  f"state={int(d.dut.state.value)} pc={int(d.dut.pc.value)} "
                  f"dly={int(d.dut.bit_dly.value)} cnt={int(d.dut.bit_cnt.value)} "
                  f"2h={int(d.dut.second_half.value)}")
        w.ext = ext
        raw = w.compute_raw()
        d.raw.value = raw
        d.tx_push.value = int(tx_push)
        d.tx_byte.value = tx_byte
        d.rx_pop.value = int(rx_pop)

        level, rise, fall = w.synced()
        self.model.step(level, rise, fall,
                        host_tx_push=tx_push, host_tx_byte=tx_byte,
                        host_rx_pop=rx_pop)

        await Timer(5, unit="ns")     # 1 ps after the next rising edge

        w.cur_drv = {
            "data": (int(d.drv_data_lvl.value), int(d.drv_data_oe.value)),
            "clk": (int(d.drv_clk_lvl.value), int(d.drv_clk_oe.value)),
            "aux": (int(d.drv_aux_lvl.value), int(d.drv_aux_oe.value)),
        }
        rtl = read_rtl(d)
        if self.cycle < int(os.environ.get("PE_DEBUG", "0")):
            gout = self.model.outputs()
            import cocotb.utils as _cu2
            print(f"[dbg c{self.cycle} t={_cu2.get_sim_time('ns')}] "
                  f"rtl_state={int(d.dut.state.value)} "
                  f"rtl_pc={int(d.dut.pc.value)} "
                  f"rtl_dly={rtl.get('bit_dly')} rtl_cnt={rtl.get('bit_cnt')} "
                  f"rtl_2h={rtl.get('second_half')} "
                  f"g_state={self.model.state} g_pc={self.model.pc} "
                  f"g_dly={getattr(self.model,'bit_dly',None)} "
                  f"g_cnt={getattr(self.model,'bit_cnt',None)} "
                  f"g_2h={getattr(self.model,'second_half',None)} "
                  f"rtl={rtl['data']} g={gout['data']}")
        compare(rtl, self.model, self.cycle)

        vp = w.maps["DATA"]
        if vp < 19:
            self.tx_pin_log.append((self.cycle, rtl["data"][0]))
        vp_c = w.maps["CLK"]
        if vp_c < 19:
            self.clk_pin_log.append((self.cycle, rtl["clk"][0]))

        w.advance_history(raw)
        self.cycle += 1


def decode_uart_from_log(log, bit_period):
    """Decode UART 8N1 LSB-first frames from a (cycle, level) TX log.
    Wire timing produced by the ISA: start change at t0, bit k change at
    t0 + bit_period + k*bit_period, stop at t0 + 9*bit_period + 2."""
    frames = []
    i = 0
    n = len(log)
    levels = [lvl for _, lvl in log]
    while i < n - 1:
        # find a falling edge (start bit)
        if levels[i] == 1 and levels[i + 1] == 0:
            start = i + 1
            byte = 0
            ok = True
            for b in range(8):
                idx = start + bit_period + b * bit_period + bit_period // 2
                if idx >= n:
                    ok = False
                    break
                if levels[idx]:
                    byte |= 1 << b
            if ok:
                stop_idx = start + 9 * bit_period + bit_period // 2 + 2
                if stop_idx < n and levels[stop_idx] == 1:
                    frames.append(byte)
                    # resume INSIDE this frame's stop bit so the next
                    # frame's start edge (as early as +2 cycles later)
                    # is not skipped over
                    i = stop_idx
                    continue
        i += 1
    return frames
