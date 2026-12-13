#!/usr/bin/env python3
"""
fst_to_vcd.py — FST -> VCD with the declarations signal decoders can read.

Why this exists
---------------
``fst2vcd`` (GTKWave) emits every module parameter as a VCD variable of type
``parameter``.  sigrok's VCD importer rejects that type outright::

    sr: input/vcd: Unsupported signal type: 'parameter'

and then aborts, so ``sigrok-cli`` decodes nothing from a converted dump.  The
parameters are constants, so dropping their declarations and value changes
loses nothing for protocol decoding.

Usage (inside WSL, after tools/wave.sh has produced an FST):

  python3 tools/fst_to_vcd.py build/waves/uart_tx.icarus.fst
  python3 tools/fst_to_vcd.py build/waves/*.fst --outdir build/vcd
  python3 tools/fst_to_vcd.py in.fst -o out.vcd --fst2vcd /usr/bin/fst2vcd

Then:

  sigrok-cli -i build/waves/uart_tx.vcd -I vcd --show

``fst2vcd`` is in the distribution's ``gtkwave`` package (``apt install
gtkwave``), in OSS CAD Suite, and in the GTKWave Windows build.
"""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

PARAM_DECL = re.compile(r"^\$var\s+parameter\s+\d+\s+(\S+)\s")
# value changes: 0!  x"  b0101 #  B...  r1.5  (scalar form has no space)
VALUE_CHANGE = re.compile(r"^[bBrR]?[01xzXZ]+\s+(\S+)$")
SCALAR_CHANGE = re.compile(r"^[01xzXZ](\S+)$")


def find_fst2vcd(explicit=None):
    if explicit:
        return explicit
    found = shutil.which("fst2vcd")
    if found:
        return found
    cand = Path.home() / "tools/oss-cad-suite/bin/fst2vcd"
    if cand.exists():
        return str(cand)
    return None


def convert(fst2vcd, fst, out):
    """Run fst2vcd and strip the parameter declarations it emits."""
    proc = subprocess.run([fst2vcd, str(fst)], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{fst2vcd} {fst} failed ({proc.returncode}): "
            f"{proc.stderr.decode(errors='replace').strip()}"
        )

    lines = proc.stdout.decode("utf-8", errors="replace").splitlines(keepends=True)
    ids, kept, dropped = set(), [], 0
    in_header = True
    for line in lines:
        if in_header:
            m = PARAM_DECL.match(line)
            if m:
                ids.add(m.group(1))
                dropped += 1
                continue
            if line.startswith("$enddefinitions"):
                in_header = False
            kept.append(line)
            continue

        m = VALUE_CHANGE.match(line.strip())
        if m is None:
            m = SCALAR_CHANGE.match(line.strip())
        if m and m.group(1) in ids:
            continue
        kept.append(line)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(kept), encoding="utf-8", newline="")
    return dropped, len(ids)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    ap.add_argument("fst", nargs="+", type=Path, help="input FST file(s)")
    ap.add_argument("-o", "--output", type=Path,
                    help="output VCD (only with a single input)")
    ap.add_argument("--outdir", type=Path,
                    help="write <stem>.vcd here instead of beside the input")
    ap.add_argument("--fst2vcd", help="path to fst2vcd (default: PATH)")
    args = ap.parse_args(argv)

    fst2vcd = find_fst2vcd(args.fst2vcd)
    if fst2vcd is None:
        print("error: fst2vcd not found (apt install gtkwave, or --fst2vcd)",
              file=sys.stderr)
        return 2
    if args.output and len(args.fst) > 1:
        print("error: -o takes exactly one input", file=sys.stderr)
        return 2

    for fst in args.fst:
        out = args.output or (args.outdir or fst.parent) / (fst.stem + ".vcd")
        dropped, ids = convert(fst2vcd, fst, out)
        print(f"{fst} -> {out}  (dropped {dropped} parameter decls, {ids} ids)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
