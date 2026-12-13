# SPDX-License-Identifier: Apache-2.0
"""
test_emu.py — scripted chip emulation: the whole tt_um_protoemu in sim.

This is a *bench*, not a proof. It loads a system (a `tools/sysgen.py`
manifest, or one program), drives the real host SPI port, optionally jumpers
a line back on itself, runs a fixed number of cycles and reports what actually
appeared on the 19 virtual pins as JSON. `make emu` wraps it.

Why it exists: the co-simulation suites assert specific behaviours; this
answers "what does the chip do with *this* program and *these* bytes?" without
writing a new test, which is the loop an agent needs while iterating on
microcode or pin maps.

All behaviour comes from env (make passes it):

  EMU_SYS       path to <name>.sys.json from tools/sysgen.py (wins over EMU_PROG)
  EMU_PROG      program stem for a one-engine run (default uart_tx)
  EMU_ENG       engine index for EMU_PROG (default 0)
  EMU_BP        bit period in clk cycles for every engine (default 16)
  EMU_HOST      bytes for HOST_TX (reg 0x03); needs a .bridge 3 <dst>
  EMU_PUSH      bytes for the engine TX FIFO (reg base+0x9)
  EMU_DRIVE     "<vpin>,<hex>,<hex>..." drive 8N1 frames onto a vpin
  EMU_CYCLES    cycles to run after start (default 70*BP)
  EMU_LOOPBACK  1 = jumper vpin 8 (uio[3]) to vpin 3 (ui_in[6])
  EMU_EXPECT_FRAMES  bytes the decoded TX frames must equal (hex); turns the
                bench into a check. Without it the exit code means only "the
                simulation finished" — the report carries verdict
                "observed-only" and no assertion is made.
  EMU_EXT_IN    override the 5 pull-up input bits (hex, default 0x1f)
  EMU_EXT_UIO   override the 8 pull-up IO bits    (hex, default 0xff)
  EMU_OUT       also write the JSON report to this path

Byte lists are hex ("A7,53,00" or "0xA7,0x53").
"""

import json
import os
from pathlib import Path

import cocotb

from harness_top import (bring_up, decode_uart, load_engine, spi_xfer,
                         start_engine, uart_wave)

VPIN_NONE = 31


def _bytes(var):
    raw = os.environ.get(var, "").strip()
    if not raw:
        return []
    out = []
    for tok in raw.replace(" ", ",").split(","):
        if not tok:
            continue
        out.append(int(tok, 16) & 0xFF)
    return out


def _vpin_of_pin(sim, vp):
    """The chip-level level of one virtual pin, after the last step."""
    if vp <= 4:                                  # ui_in[3..7], input only
        return (int(sim.dut.ui_in.value) >> (vp + 3)) & 1
    if vp <= 12:                                 # uio[0..7], bidirectional
        i = vp - 5
        if (sim.uio_oe >> i) & 1:
            return (sim.uio_out >> i) & 1
        return (int(sim.dut.uio_in.value) >> i) & 1
    return (sim.uo >> (vp - 11)) & 1             # uo_out[2..7], output only


def _mask_for(vp, lvl):
    """((in_mask, in_value), (uio_mask, uio_value)) for driving one vpin.

    Mask and value are different bits: clearing a line needs the mask, and
    ORing the value sets it. Using the value as the mask made every `0`
    level a no-op, so EMU_DRIVE could never produce a start bit.
    """
    if vp <= 4:
        bit = 1 << vp
        return (bit, lvl << vp), (0, 0)
    if vp <= 12:
        shift = vp - 5
        bit = 1 << shift
        return (0, 0), (bit, lvl << shift)
    raise SystemExit(f"EMU_DRIVE: vpin {vp} is output-only")


def _wave_for(data, bp):
    """idle, one 8N1 frame per byte, idle - a level per cycle."""
    wave = [1] * (4 * bp)
    for b in data:
        wave += uart_wave(b, bp) + [1] * (2 * bp)
    return wave


class _Sampler:
    """Per-cycle pin record: transitions for all pins, full level log for TX.

    The full log is O(cycles * TX pins) and is only decodable input; cap it so
    a long CYCLES run cannot fill memory with tuples it will never use.
    """

    LOG_CAP = 200_000

    def __init__(self, tx_vpins, keep_log=True):
        self.keep_log = keep_log
        self.tx_vpins = tx_vpins
        self.last = {}
        self.transitions = {vp: 0 for vp in range(19)}
        self.logs = {vp: [] for vp in tx_vpins}
        self.cycle = 0
        self.final = {}

    def __call__(self, sim):
        self.cycle += 1
        for vp in range(19):
            lvl = _vpin_of_pin(sim, vp)
            prev = self.last.get(vp)
            if prev is not None and lvl != prev:
                self.transitions[vp] += 1
            self.last[vp] = lvl
        if self.keep_log:
            for vp in self.tx_vpins:
                self.logs[vp].append((self.cycle, _vpin_of_pin(sim, vp)))
        self.final = dict(self.last)


def _report(name, sampler, cfgs, tx_bp, bp_forced, cycles, host_rx,
            extra_warnings=()):
    frames = {}
    for vp in sampler.tx_vpins:
        frames[str(vp)] = decode_uart(sampler.logs[vp], tx_bp.get(vp, 16))
    # A bench cannot fail, but it must not look healthy while saying nothing:
    # an engine that drives a TX pin with no edges is the common failure
    # (halted, mis-mapped, never fed), and that is worth naming.
    warnings = list(extra_warnings)
    if not sampler.tx_vpins:
        warnings.append("no engine maps a TX pin (every DATA map is 31)")
    for vp in sampler.tx_vpins:
        if sampler.transitions.get(vp, 0) == 0:
            warnings.append(f"no edge on TX pin {vp}: engine idle, halted, "
                            f"or the program never ran")
    if not sampler.keep_log and sampler.tx_vpins:
        warnings.append("log capped: frames not decoded for this cycle count")
    return {
        "warnings": warnings,
        "bench": "chip-emulation",
        "target": name,
        "bp": tx_bp,
        "bp_forced": bp_forced,
        "cycles": cycles,
        "observed": {
            "tx_vpins": sampler.tx_vpins,
            "tx_frames": frames,
            "host_rx": host_rx,
        },
        "pins": {
            "transitions": sampler.transitions,
            "final": sampler.final,
        },
        "engines": [
            {"index": i, "map": c.get("map"), "bit_period": c.get("bit_period")}
            for i, c in cfgs.items()
        ],
    }


async def _drain_host_rx(sim, ext_in, ext_uio, loopback, limit=8):
    got = []
    for _ in range(limit):
        status = await spi_xfer(sim, 0x06, read=True, ext_in=ext_in,
                                ext_uio=ext_uio, loopback=loopback)
        # 0x06 = {data[15:8], 2'd0, hrx_count[5:1], full[0]} (pe_top.v:373).
        # mask 0x1F only "works" for the empty test; the count is [5:1].
        if ((status >> 1) & 0x1F) == 0:
            break
        got.append((await spi_xfer(sim, 0x04, read=True, ext_in=ext_in,
                                   ext_uio=ext_uio, loopback=loopback)) & 0xFF)
    return got


@cocotb.test()
async def test_chip_emulation(dut):
    """Load a system, run it, report the pins. Never asserts on behaviour."""
    sys_json = os.environ.get("EMU_SYS", "").strip()
    prog = os.environ.get("EMU_PROG", "").strip() or "uart_tx"
    eng = int(os.environ.get("EMU_ENG", "0") or 0)
    # EMU_BP unset/empty means "use each program's own .bit_period". The
    # make target passes a small BP for speed, which is legitimate but must
    # not be sold as the program's timing: the report says which was used.
    bp_arg = os.environ.get("EMU_BP", "").strip()
    bp = int(bp_arg) if bp_arg else None
    host_bytes = _bytes("EMU_HOST")
    push_bytes = _bytes("EMU_PUSH")
    loopback = os.environ.get("EMU_LOOPBACK", "0") == "1"
    ext_in = int(os.environ.get("EMU_EXT_IN", "1f") or "1f", 16)
    ext_uio = int(os.environ.get("EMU_EXT_UIO", "ff") or "ff", 16)
    n_cycles = int(os.environ.get("EMU_CYCLES", "0") or 0)

    drive = os.environ.get("EMU_DRIVE", "").strip()
    drive_vp = None
    drive_wave = []
    extra_warnings = []
    if drive:
        parts = drive.split(",")
        drive_vp = int(parts[0])
        # the bit period of the engine that listens on this pin, else 16
        drive_bp = bp
        drive_wave_bytes = [int(p, 16) & 0xFF for p in parts[1:]]

    sim = await bring_up(dut)

    cfgs = {}
    routes = []
    if sys_json:
        manifest = json.loads(Path(sys_json).read_text())
        for e in manifest["engines"]:
            stem = Path(e["bin"]).stem
            _, cfg = await load_engine(sim, e["index"], stem, bp=bp,
                                       ext_in=ext_in, ext_uio=ext_uio)
            cfgs[e["index"]] = cfg
        routes = manifest.get("routes", [])
        for r in routes:                                  # ROUTEx = 0x80 | dst
            await spi_xfer(sim, 0x08 + r["src"], 0x80 | r["dst"],
                           ext_in=ext_in, ext_uio=ext_uio)
        enable = 0
        for r in routes:                                  # BRIDGE_EN: per source
            enable |= 1 << r["src"]
        await spi_xfer(sim, 0x07, enable, ext_in=ext_in, ext_uio=ext_uio)
        # 0x0C PIN_CLASS: 1 = open drain (pe_top.v:294). A .sys that declares
        # open-drain pins must be emulated with them, or the wired-AND case
        # is silently modelled push-pull.
        pc_mask = 0
        for vp, cls in (manifest.get("pin_class") or {}).items():
            if int(cls):
                pc_mask |= 1 << int(vp)
        await spi_xfer(sim, 0x0C, pc_mask, ext_in=ext_in, ext_uio=ext_uio)
        name = Path(sys_json).name
    else:
        _, cfg = await load_engine(sim, eng, prog, bp=bp, ext_in=ext_in,
                                   ext_uio=ext_uio)
        cfgs[eng] = cfg
        routes = []
        name = f"{prog} (engine {eng})"

    # Effective bit period per pin: the program's own unless EMU_BP forced
    # one. Decoding at the wrong BP produces plausible-looking byte soup.
    tx_bp, rx_bp = {}, {}
    for cfg in cfgs.values():
        eff = bp or cfg.get("bit_period") or 16
        if cfg["map"]["DATA"] != VPIN_NONE:
            tx_bp[cfg["map"]["DATA"]] = eff
        if cfg["map"]["DIN"] != VPIN_NONE:
            rx_bp[cfg["map"]["DIN"]] = eff
    base_bp = bp or (next(iter(tx_bp.values()) if tx_bp else rx_bp.values(), 16))
    if not n_cycles:
        n_cycles = 70 * base_bp
    if drive_vp is not None:
        drive_bp_eff = rx_bp.get(drive_vp, base_bp)
        drive_wave = _wave_for(drive_wave_bytes, drive_bp_eff)
        # The receive path samples through pe_sync's 2-3 cycle latency; at
        # small BP that is a large fraction of a bit and the first bit is
        # mis-sampled (observed: 0x3C arrives as 0x9E at BP=16, correct at
        # BP=64). Say so rather than report plausible garbage.
        if drive_bp_eff < 32:
            extra_warnings = [
                f"EMU_DRIVE on vpin {drive_vp} at BP={drive_bp_eff}: the "
                f"pe_sync latency is a large fraction of a bit; the top "
                f"suite drives receive lines at BP=64"]

    # Attach the sampler before anything starts, so the level log begins on
    # an idle (high) line: decode_uart frames off 1->0 edges, and a log that
    # starts mid-frame invents a byte out of the data bits.
    tx_vpins = sorted({c["map"]["DATA"] for c in cfgs.values()
                       if c["map"]["DATA"] != VPIN_NONE})
    sampler = _Sampler(tx_vpins, keep_log=(n_cycles or 0) <= _Sampler.LOG_CAP)
    sim.on_step = sampler

    if sys_json:
        for e in manifest["engines"]:
            await start_engine(sim, e["index"], ext_in=ext_in,
                               ext_uio=ext_uio)
    else:
        await start_engine(sim, eng, ext_in=ext_in, ext_uio=ext_uio)

    # Bytes into the byte path: HOST_TX only when a route sources it.
    if host_bytes:
        if any(r["src"] == 3 for r in routes):
            for b in host_bytes:
                await spi_xfer(sim, 0x03, b, ext_in=ext_in, ext_uio=ext_uio,
                               loopback=loopback)
        else:
            dut._log.warning("EMU_HOST ignored: no route with src 3")
    for b in push_bytes:
        await spi_xfer(sim, 0x10 + 0x10 * eng + 0x9, b, ext_in=ext_in,
                       ext_uio=ext_uio, loopback=loopback)

    base = sampler.cycle
    i = 0
    while sampler.cycle - base < n_cycles:
        di, du = ext_in, ext_uio
        if drive_vp is not None and i < len(drive_wave):
            (in_mask, in_val), (uio_mask, uio_val) = _mask_for(
                drive_vp, drive_wave[i])
            di = (ext_in & ~in_mask) | in_val
            du = (ext_uio & ~uio_mask) | uio_val
        await sim.step(ext_in=di, ext_uio=du, loopback=loopback)
        i += 1

    host_rx = await _drain_host_rx(sim, ext_in, ext_uio, loopback) \
        if any(r["dst"] == 3 for r in routes) else []

    report = _report(name, sampler, cfgs, tx_bp, bool(bp), sampler.cycle - base,
                     host_rx, extra_warnings)

    # Observed-only by default: this bench reports, it does not assert. Give
    # it EXPECT_FRAMES and it becomes a check that can fail.
    expect = _bytes("EMU_EXPECT_FRAMES")
    decoded = [b for frames in report["observed"]["tx_frames"].values()
               for b in frames]
    report["verdict"] = "asserted" if expect else "observed-only"
    text = json.dumps(report, indent=2)
    print("EMU_REPORT " + json.dumps(report, sort_keys=True))
    out = os.environ.get("EMU_OUT", "").strip()
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text + "\n")

    if expect:
        assert decoded[:len(expect)] == expect, (
            f"EMU_EXPECT_FRAMES={expect} but decoded {decoded} "
            f"(tx_frames={report['observed']['tx_frames']}, bp={tx_bp})")
