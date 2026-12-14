#!/usr/bin/env python3
"""
sysgen.py — assemble a multi-engine system and validate the bridge/pin rules.

A .sys file (comments start with '#' or ';'):

    .engine <0..2> <program.asm>      # program for that engine slice
    .bridge <src> <dst>               # src: 0..2 engine RX, 3 host TX
                                      # dst: 0..2 engine TX, 3 host RX
    .pin_class <0..18> pushpull|open_drain
    .bp <0..2> <cycles>               # optional bit-period override

Rules enforced here (the W3 timing-admission work):
  * one route per source and one producer per destination (the mux has no
    arbitration by design);
  * two engines may not drive the same output vpin (one driver per pin);
  * engine indices, vpins and bit periods are in range;
  * an engine cannot bridge to itself.

Usage:
    python3 tools/sysgen.py systems/spi_uart_bridge.sys -o build/spi_uart_bridge
    python3 tools/sysgen.py systems/spi_uart_bridge.sys --check

Output: <out>.sys.json with per-engine program/config and the route table.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class SysError(Exception):
    pass


def parse_sys(path):
    engines = {}
    bridges = []
    pin_class = {}
    bps = {}

    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        text = line.split("#", 1)[0].split(";", 1)[0].strip()
        if not text:
            continue
        parts = text.split()
        d = parts[0].lower()
        if d == ".engine":
            if len(parts) != 3:
                raise SysError(f"line {lineno}: .engine needs <n> <program>")
            eng = int(parts[1], 0)
            if not 0 <= eng <= 2:
                raise SysError(f"line {lineno}: engine {eng} out of range 0..2")
            if eng in engines:
                raise SysError(f"line {lineno}: engine {eng} defined twice")
            engines[eng] = parts[2]
        elif d == ".bridge":
            if len(parts) != 3:
                raise SysError(f"line {lineno}: .bridge needs <src> <dst>")
            bridges.append((int(parts[1], 0), int(parts[2], 0), lineno))
        elif d == ".pin_class":
            if len(parts) != 3:
                raise SysError(f"line {lineno}: .pin_class needs <vpin> <class>")
            vp = int(parts[1], 0)
            cls = parts[2].lower()
            if not 0 <= vp <= 18:
                raise SysError(f"line {lineno}: vpin {vp} out of range 0..18")
            if cls not in ("pushpull", "push_pull", "0", "open_drain", "od", "1"):
                raise SysError(f"line {lineno}: bad pin class '{parts[2]}'")
            od = cls in ("open_drain", "od", "1")
            # Open-drain exists only on the uio pins. 0..4 are ui_in inputs the
            # top cannot drive at all, and 13..18 are uo_out with no output
            # enable: with the class bit set the RTL drives them HIGH on
            # release (src/pe_top.v:640-655), so the line fights the bus
            # instead of letting go. Declaring od there would be a silent lie.
            if od and vp < 5:
                raise SysError(
                    f"line {lineno}: vpin {vp} is a ui_in input the top cannot "
                    f"drive; open-drain needs a uio pin (5..12)")
            if od and vp >= 13:
                raise SysError(
                    f"line {lineno}: vpin {vp} is uo_out and has no output "
                    f"enable: the RTL drives it high on release, so it cannot "
                    f"be open-drain; use a uio pin (5..12)")
            pin_class[vp] = 1 if od else 0
        elif d == ".bp":
            if len(parts) != 3:
                raise SysError(f"line {lineno}: .bp needs <engine> <cycles>")
            eng = int(parts[1], 0)
            bp = int(parts[2], 0)
            if not 0 <= eng <= 2:
                raise SysError(f"line {lineno}: engine {eng} out of range")
            if not 1 <= bp <= 65535:
                raise SysError(f"line {lineno}: bit period out of range")
            bps[eng] = bp
        else:
            raise SysError(f"line {lineno}: unknown directive '{d}'")

    if not engines:
        raise SysError("no .engine directives")

    # bridge rules -------------------------------------------------------
    seen_src, seen_dst = {}, {}
    for src, dst, lineno in bridges:
        if not 0 <= src <= 3:
            raise SysError(f"line {lineno}: bridge source {src} out of range 0..3")
        if not 0 <= dst <= 3:
            raise SysError(f"line {lineno}: bridge dest {dst} out of range 0..3")
        if src == dst:
            raise SysError(f"line {lineno}: bridge {src}->{dst} is a self-loop")
        if src in seen_src:
            raise SysError(
                f"line {lineno}: source {src} already has a subscriber "
                f"(line {seen_src[src]}); one subscriber per source")
        if dst in seen_dst:
            raise SysError(
                f"line {lineno}: destination {dst} already has a producer "
                f"(line {seen_dst[dst]}); the mux has no arbitration")
        seen_src[src] = lineno
        seen_dst[dst] = lineno

    return engines, bridges, pin_class, bps


def build_manifest(sys_path, out_stem):
    engines, bridges, pin_class, bps = parse_sys(sys_path)
    manifest = {"engines": [], "routes": [], "pin_class": {}, "source": str(sys_path)}

    used_out = {}
    for eng in sorted(engines):
        prog = ROOT / engines[eng]
        if not prog.exists():
            raise SysError(f"engine {eng}: program not found: {engines[eng]}")
        out = ROOT / "build" / prog.stem
        subprocess.run([sys.executable, str(ROOT / "tools" / "asm.py"),
                        str(prog), "-o", str(out)], check=True)
        cfg = json.loads((out.with_suffix(".cfg.json")).read_text())

        for slot in ("DATA", "CLK", "AUX"):
            vp = cfg["map"][slot]
            if vp == 31:
                continue
            if not 0 <= vp <= 18:
                raise SysError(f"engine {eng}: {slot} vpin {vp} out of range")
            if vp in used_out:
                raise SysError(
                    f"engine {eng}: {slot} vpin {vp} already driven by "
                    f"engine {used_out[vp]} (one driver per pin)")
            used_out[vp] = eng
        for slot in ("DIN", "CIN", "AIN"):
            vp = cfg["map"][slot]
            if vp != 31 and not 0 <= vp <= 18:
                raise SysError(f"engine {eng}: {slot} vpin {vp} out of range")

        manifest["engines"].append({
            "index": eng,
            "program": engines[eng],
            "hex": str(out.with_suffix(".hex")),
            "bin": str(out.with_suffix(".bin")),
            "cfg": cfg,
            "bit_period": bps.get(eng, cfg["bit_period"]),
        })

    manifest["routes"] = [{"src": s, "dst": d} for s, d, _ in bridges]
    manifest["pin_class"] = {str(k): v for k, v in sorted(pin_class.items())}

    out_path = Path(str(out_stem) + ".sys.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest, out_path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sys")
    ap.add_argument("-o", "--out", help="output stem (default: build/<sys stem>)")
    ap.add_argument("--check", action="store_true",
                    help="validate only; do not write the manifest")
    args = ap.parse_args()

    sys_path = Path(args.sys)
    if not sys_path.is_absolute():
        sys_path = ROOT / sys_path
    out_stem = args.out or str(ROOT / "build" / sys_path.stem)

    try:
        manifest, out_path = build_manifest(sys_path, out_stem)
    except SysError as e:
        print(f"sysgen error: {e}", file=sys.stderr)
        return 1

    if not args.check:
        print(f"{sys_path.name}: {len(manifest['engines'])} engine(s), "
              f"{len(manifest['routes'])} route(s) -> {out_path}")
        for e in manifest["engines"]:
            print(f"  engine {e['index']}: {e['program']} "
                  f"(bp={e['bit_period']})")
        for r in manifest["routes"]:
            print(f"  route  {r['src']} -> {r['dst']}")
    else:
        print(f"{sys_path.name}: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
