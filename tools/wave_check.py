#!/usr/bin/env python3
"""
wave_check.py — validate the GTKWave save files against a captured FST.

Two checks per save file:
  1. every signal named in the .gtkw exists in the FST's variable table
     (so the save file opens with the real datapath, not an empty pane);
  2. GTKWave loads the save file without an error (headless with
     ``xvfb-run gtkwave -x`` when available).

Usage (inside WSL, after tools/wave.sh has produced an FST):
  python3 tools/wave_check.py
  python3 tools/wave_check.py --fst build/waves/usb_rx_good.icarus.fst
  python3 tools/wave_check.py --no-load-check

Exit status 0 only if every save file passes.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WAVES = REPO / "verif" / "engine" / "waves"
HOME = Path.home()


def find_tool(name):
    found = shutil.which(name)
    if found:
        return found
    cand = HOME / "tools/oss-cad-suite/bin" / name
    return str(cand) if cand.exists() else None


def fst_names(fst, fst2vcd):
    vcd = subprocess.run([fst2vcd, str(fst)], capture_output=True,
                         text=True, check=True).stdout
    scopes, names = [], set()
    for line in vcd.splitlines():
        if line.startswith("$scope"):
            scopes.append(line.split()[2])
        elif line.startswith("$upscope"):
            if scopes:
                scopes.pop()
        elif line.startswith("$var"):
            parts = line.split()
            name = parts[4]
            rng = parts[5] if parts[-1] == "$end" and len(parts) == 7 else ""
            names.add(".".join(scopes + [name + rng]))
    return names


def save_signals(path):
    out = []
    for line in path.read_text().splitlines():
        s = line.strip()
        if not s or s[0] in "[*@-":
            continue
        out.append(s)
    return out


def default_fst():
    candidates = [
        HOME / "asic/protoemu/build/waves/uart_tx.icarus.fst",
        REPO / "build/waves/uart_tx.icarus.fst",
    ]
    for c in candidates:
        if c.exists():
            return c
    found = sorted((HOME / "asic/protoemu/build/waves").glob("*.fst"))
    if found:
        return found[0]
    found = sorted((REPO / "build/waves").glob("*.fst"))
    return found[0] if found else None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fst", type=Path,
                    help="FST to validate against (default: newest capture)")
    ap.add_argument("--no-load-check", action="store_true",
                    help="skip the headless GTKWave load test")
    args = ap.parse_args()

    fst = args.fst or default_fst()
    if not fst or not fst.exists():
        sys.exit("no FST found — run: bash tools/wave.sh uart_tx --no-gui")
    fst2vcd = find_tool("fst2vcd")
    if not fst2vcd:
        sys.exit("fst2vcd not found — source env.sh first")

    existing = fst_names(fst, fst2vcd)
    gtkwave = find_tool("gtkwave")
    xvfb = find_tool("xvfb-run")

    print(f"FST: {fst}")
    print(f"signals in FST: {len(existing)}")
    problems = 0
    for g in sorted(WAVES.glob("*.gtkw")):
        sigs = save_signals(g)
        missing = [s for s in sigs if s not in existing]
        status = "OK" if not missing else f"{len(missing)} MISSING"
        print(f"{g.name:22s} signals={len(sigs):3d}  {status}")
        for m in missing:
            print(f"    missing: {m}")
        problems += len(missing)

        if not args.no_load_check and gtkwave and xvfb:
            rc = subprocess.run(
                [xvfb, "-a", gtkwave, "-x", "-a", str(g), str(fst)],
                capture_output=True, timeout=60).returncode
            if rc != 0:
                print(f"    GTKWave load failed (rc={rc})")
                problems += 1
        elif not args.no_load_check:
            print("    (GTKWave/xvfb-run unavailable — load check skipped)")

    print("WAVE_CHECK_OK" if problems == 0 else f"WAVE_CHECK_FAILED ({problems})")
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
